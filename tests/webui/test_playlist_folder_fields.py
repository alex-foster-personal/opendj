"""#15606: GET and POST /playlists carry a playlist's folder (``parent_id``) and ``kind``.

[if] GET /playlists drops parent_id or kind, or POST cannot place a new list in one call [then] fail, [else stop].

A refused parent answers the organization route's error and creates nothing.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.shared.state.events import EventBus
from apps.shared.state.writer import StateWriter
from apps.webui.server.app import create_app
from apps.webui.server.inbox_playlist import INBOX_PLAYLIST_ID
from apps.webui.server.routes import playlist_write
from apps.webui.server.sqlite_backend import SqliteBackend

pytestmark = pytest.mark.requirement("LIBORG-15960")

HEADERS = {"X-Undo-Session": "s"}


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    path = tmp_path / "state" / "state.db"
    path.parent.mkdir(parents=True)
    conn = state_db.open_rw(path)
    bus = EventBus()
    try:
        StateWriter(conn, bus=bus, actor="test-seed").close()
    finally:
        bus.close()
        conn.close()
    app = create_app(
        backend=SqliteBackend(path),
        state_db_path=str(path),
        bind_host="127.0.0.1",
        hostname="test-host",
        mount_frontend=False,
    )
    with TestClient(app) as c:
        yield c
    playlist_write.close_store(app)


def _rows(client: TestClient) -> dict[str, dict]:
    r = client.get("/api/v1/playlists", params={"availability": "skip"})
    assert r.status_code == 200, r.text
    return {row["name"]: row for row in r.json() if row["playlist_id"] != INBOX_PLAYLIST_ID}


def _create(client: TestClient, body: dict) -> str:
    r = client.post("/api/v1/playlists", json=body, headers=HEADERS)
    assert r.status_code == 201, r.text
    return r.json()["playlist_id"]


def test_get_carries_parent_and_kind_after_an_organization_move(client: TestClient) -> None:
    folder = _create(client, {"name": "Strings"})
    moved = _create(client, {"name": "Cellos"})
    _create(client, {"name": "Loose"})
    for playlist_id, change in ((folder, {"kind": "folder"}), (moved, {"parent_id": folder})):
        r = client.put(f"/api/v1/playlists/{playlist_id}/organization", json=change, headers=HEADERS)
        assert r.status_code == 200, r.text
    rows = _rows(client)
    assert (rows["Cellos"]["parent_id"], rows["Cellos"]["kind"]) == (folder, "playlist")
    assert (rows["Strings"]["parent_id"], rows["Strings"]["kind"]) == (None, "folder")
    assert (rows["Loose"]["parent_id"], rows["Loose"]["kind"]) == (None, "playlist")


def test_post_places_a_new_playlist_under_a_folder_in_one_call(client: TestClient) -> None:
    folder = _create(client, {"name": "Strings", "kind": "folder"})
    violins = _create(client, {"name": "Violins", "parent_id": folder, "kind": "playlist"})
    rows = _rows(client)
    assert rows["Strings"]["kind"] == "folder"
    assert rows["Violins"]["playlist_id"] == violins
    assert (rows["Violins"]["parent_id"], rows["Violins"]["kind"]) == (folder, "playlist")


@pytest.mark.parametrize(
    ("parent", "status", "error"),
    [("missing", 404, "NOT_FOUND"), ("not-a-folder", 422, "INVARIANT")],
)
def test_post_with_a_refused_parent_answers_the_organization_error_and_creates_nothing(
    client: TestClient, parent: str, status: int, error: str
) -> None:
    plain = _create(client, {"name": "Plain"})
    parent_id = plain if parent == "not-a-folder" else "no-such-playlist"
    organized = client.put(
        f"/api/v1/playlists/{_create(client, {'name': 'Probe'})}/organization",
        json={"parent_id": parent_id},
        headers=HEADERS,
    )
    before = set(_rows(client))
    r = client.post(
        "/api/v1/playlists",
        json={"name": "Violins", "parent_id": parent_id, "kind": "playlist"},
        headers=HEADERS,
    )
    assert (r.status_code, r.json()["detail"]["error"]) == (status, error)
    assert r.json() == organized.json()
    assert set(_rows(client)) == before
