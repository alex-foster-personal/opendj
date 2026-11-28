"""SC-16793: sign-in, track list and set upload through the real routes and client, against the loopback stub.

[if] sign-in, the track list or a set upload breaks on the real routes [then] fail, [else stop].
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.sets.paths import joined_recording_path
from apps.soundcloud.contract import UPLOAD_RIGHTS_REMINDER
from apps.soundcloud.http import SettingsFile, SoundcloudService
from apps.soundcloud.store import ACCESS_TOKEN, CLIENT_SECRET_ENV, REFRESH_TOKEN
from apps.webui.server.routes import soundcloud as sc_routes
from tests.sets.test_soundcloud_export import _seed_session
from tests.sets.test_split_tracks import THREE_PLAY_TIMELINE, _segment, _write_wav
from tests.soundcloud.sc_stub import CLIENT_ID, CLIENT_SECRET, MemoryStore, StubState, soundcloud_stub

REDIRECT = "https://opendj.example/soundcloud/callback"
pytestmark = pytest.mark.requirement("SC-16793")


@pytest.fixture
def rig(
    tmp_path: Path, sets_root: Path, sets_state_db: Path
) -> Iterator[tuple[TestClient, SoundcloudService, StubState]]:
    with soundcloud_stub() as (endpoints, stub):
        service = SoundcloudService(
            SettingsFile(tmp_path / "soundcloud.json"), MemoryStore(), endpoints=endpoints, environ={}
        )
        app = FastAPI()
        app.include_router(sc_routes.router, prefix="/api/v1")
        app.state.soundcloud_service = service
        app.state.sets_root = sets_root
        app.state.state_db_path = str(sets_state_db)
        with TestClient(app) as client:
            yield client, service, stub


def _configure(client: TestClient) -> None:
    answer = client.put(
        "/api/v1/soundcloud/app",
        json={"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, "redirect_uri": REDIRECT},
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["configured"] is True
    assert CLIENT_SECRET not in answer.text


def _sign_in(client: TestClient, stub: StubState) -> None:
    url = client.post("/api/v1/soundcloud/sign-in", json={}).json()["authorize_url"]
    query = parse_qs(urlsplit(url).query)
    assert query["code_challenge_method"] == ["S256"] and query["response_type"] == ["code"]
    stub.codes["code-1"] = query["code_challenge"][0]  # what SoundCloud's consent page would issue
    page = client.get("/api/v1/soundcloud/oauth/callback", params={"code": "code-1", "state": query["state"][0]})
    assert page.status_code == 200, page.text
    assert "alexfdj" in page.text


def test_unconfigured_status_names_missing_and_sign_in_refuses(
    rig: tuple[TestClient, SoundcloudService, StubState],
) -> None:
    client, _service, _stub = rig
    status = client.get("/api/v1/soundcloud/status").json()
    assert status["configured"] is False
    assert "OPENDJ_SOUNDCLOUD_CLIENT_ID" in status["missing"]
    assert status["registration_url"] == "https://soundcloud.com/you/apps"
    refused = client.post("/api/v1/soundcloud/sign-in", json={})
    assert refused.status_code == 503 and "soundcloud.com/you/apps" in refused.text


def test_sign_in_stores_tokens_and_a_replayed_state_fails(rig: tuple[TestClient, SoundcloudService, StubState]) -> None:
    client, service, stub = rig
    _configure(client)
    _sign_in(client, stub)
    status = client.get("/api/v1/soundcloud/status").json()
    assert status["signed_in"] is True and status["username"] == "alexfdj"
    assert service.secrets.get(ACCESS_TOKEN) and service.secrets.get(REFRESH_TOKEN)
    assert service.secrets.get(CLIENT_SECRET_ENV) == CLIENT_SECRET
    replay = client.get("/api/v1/soundcloud/oauth/callback", params={"code": "code-1", "state": "never-issued"})
    assert replay.status_code == 400 and "start the sign-in again" in replay.text


def test_a_loopback_redirect_on_another_port_is_refused(rig: tuple[TestClient, SoundcloudService, StubState]) -> None:
    client, _service, _stub = rig
    client.put(
        "/api/v1/soundcloud/app",
        json={
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "redirect_uri": "http://127.0.0.1:1/api/v1/soundcloud/oauth/callback",
        },
    )
    refused = client.post("/api/v1/soundcloud/sign-in", json={})
    assert refused.status_code == 409 and "does not reach this engine" in refused.text


def test_stale_token_refreshes_and_stores_the_rotated_refresh_token(
    rig: tuple[TestClient, SoundcloudService, StubState],
) -> None:
    client, service, stub = rig
    _configure(client)
    _sign_in(client, stub)
    old_refresh = service.secrets.get(REFRESH_TOKEN)
    service.settings.update(expires_at=time.time() - 1)
    stub.tracks = [{"id": 7, "title": "Old mix", "permalink_url": "https://soundcloud.com/a/old", "playback_count": 42}]
    listed = client.get("/api/v1/soundcloud/tracks")
    assert listed.status_code == 200, listed.text
    assert listed.json()["tracks"][0]["playback_count"] == 42
    assert service.secrets.get(REFRESH_TOKEN) not in (None, old_refresh)
    assert old_refresh not in stub.refresh_tokens  # single use on SoundCloud's side too


def test_track_list_pages_by_next_href_and_reports_a_rate_limit(
    rig: tuple[TestClient, SoundcloudService, StubState],
) -> None:
    client, _service, stub = rig
    _configure(client)
    _sign_in(client, stub)
    stub.tracks = [{"id": n, "title": f"Mix {n}", "permalink_url": f"https://soundcloud.com/a/{n}"} for n in range(3)]
    first = client.get("/api/v1/soundcloud/tracks", params={"limit": 2}).json()
    assert [row["title"] for row in first["tracks"]] == ["Mix 0", "Mix 1"] and first["next_href"]
    second = client.get("/api/v1/soundcloud/tracks", params={"limit": 2, "next_href": first["next_href"]}).json()
    assert [row["title"] for row in second["tracks"]] == ["Mix 2"] and second["next_href"] is None
    stub.rate_limited = True
    limited = client.get("/api/v1/soundcloud/tracks")
    assert limited.status_code == 429 and "retry after 30" in limited.text


def test_upload_refuses_without_rights_and_unknown_session(
    rig: tuple[TestClient, SoundcloudService, StubState],
) -> None:
    client, _service, _stub = rig
    no_rights = client.post("/api/v1/soundcloud/uploads", json={"session_id": "s1", "acknowledge_rights": False})
    assert no_rights.status_code == 400 and no_rights.json()["detail"] == UPLOAD_RIGHTS_REMINDER
    missing = client.post("/api/v1/soundcloud/uploads", json={"session_id": "nope", "acknowledge_rights": True})
    assert missing.status_code == 404


def test_upload_sends_the_recording_with_tracklist_and_ends_with_a_permalink(
    rig: tuple[TestClient, SoundcloudService, StubState], sets_root: Path
) -> None:
    client, _service, stub = rig
    _configure(client)
    _sign_in(client, stub)
    session = _seed_session(sets_root, timeline=THREE_PLAY_TIMELINE)
    _write_wav(joined_recording_path(session, "s1"), [_segment("a", 3.0, 8000), _segment("b", 3.0, 8000)])
    started = client.post(
        "/api/v1/soundcloud/uploads",
        json={
            "session_id": "s1",
            "acknowledge_rights": True,
            "tags": ["deep house", "live"],
            "genre": "House",
            "description_intro": "Recorded live.",
        },
    )
    assert started.status_code == 202, started.text
    upload_id = started.json()["upload_id"]
    deadline = time.monotonic() + 20
    current = started.json()
    while current["state"] not in ("succeeded", "failed") and time.monotonic() < deadline:
        time.sleep(0.05)
        current = client.get(f"/api/v1/soundcloud/uploads/{upload_id}").json()
    assert current["state"] == "succeeded", current["error"]
    assert current["permalink_url"] == "https://soundcloud.com/alexfdj/set-1"
    assert current["bytes_sent"] == current["bytes_total"] > 0
    sent = stub.uploads[0]
    assert sent["title"] == "Live set, Fri 17 Apr 2026"
    assert sent["sharing"] == "private"
    assert sent["tag_list"] == '"deep house" live'
    assert sent["genre"] == "House"
    assert sent["asset_type"] == "audio/wav" and sent["asset_bytes"] == current["bytes_total"]
    assert sent["content_length"] is not None  # sized, not a chunked body
    assert sent["description"].startswith("Recorded live.\n\nTracklist:\n0:00 Artist A - Title A")


def test_upload_without_sign_in_is_401(rig: tuple[TestClient, SoundcloudService, StubState], sets_root: Path) -> None:
    client, _service, _stub = rig
    _configure(client)
    _seed_session(sets_root, timeline=THREE_PLAY_TIMELINE)
    refused = client.post("/api/v1/soundcloud/uploads", json={"session_id": "s1", "acknowledge_rights": True})
    assert refused.status_code == 401 and "sign-in" in refused.text
