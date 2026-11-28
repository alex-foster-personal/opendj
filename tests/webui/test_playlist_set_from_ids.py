"""HTTP: a set made from, and reordered to, an ordered list of stable_ids (SET-16245).

[if] POST .../sets carries stable_ids [then] the 201 set lists exactly that order, [else stop].
[if] PUT .../sets/{id}/entries carries a new order [then] the set plays it and answers previous_stable_ids, [else stop].
[if] an id is not a track of the playlist [then] both calls answer 422 unknown_tracks naming it and nothing changes, [else stop].
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.routes import playlist_write
from apps.webui.server.sqlite_backend import SqliteBackend

pytestmark = pytest.mark.requirement("SET-16245")

IDS = ["sid-a", "sid-b", "sid-c"]


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "state.db"
    state_db.open_rw(path).close()
    return path


@pytest.fixture
def client(db_path: Path) -> Iterator[TestClient]:
    app = create_app(
        backend=SqliteBackend(db_path),
        state_db_path=str(db_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        mount_frontend=False,
    )
    with TestClient(app) as c:
        yield c
    playlist_write.close_store(app)


@pytest.fixture
def playlist_id(client: TestClient, db_path: Path) -> str:
    created = client.post("/api/v1/playlists", json={"name": "Party"})
    assert created.status_code == 201, created.text
    pid = created.json()["playlist_id"]
    conn = sqlite3.connect(db_path)
    stamp = "2026-11-18T00:00:00Z"
    conn.executemany(
        "INSERT INTO tracks(stable_id, stable_id_tier, created_at, updated_at) VALUES (?, 'inferred', ?, ?)",
        [(sid, stamp, stamp) for sid in IDS],
    )
    conn.executemany(
        "INSERT INTO playlist_memberships(playlist_id, stable_id, position) VALUES (?, ?, ?)",
        [(pid, sid, i) for i, sid in enumerate(IDS)],
    )
    conn.commit()
    conn.close()
    return pid


def _order(body: dict) -> list[str]:
    return [e["stable_id"] for e in sorted(body["entries"], key=lambda e: e["position"])]


def test_create_from_ids_then_reorder_and_undo(client: TestClient, playlist_id: str) -> None:
    """[if] a set is made c, a then put to b, c, a then put back [then] each answer shows that order, [else stop]."""
    created = client.post(
        f"/api/v1/playlists/{playlist_id}/sets", json={"name": "Hour", "stable_ids": ["sid-c", "sid-a"]}
    )
    assert created.status_code == 201, created.text
    assert _order(created.json()) == ["sid-c", "sid-a"]
    set_id = created.json()["id"]

    put = client.put(
        f"/api/v1/playlists/{playlist_id}/sets/{set_id}/entries", json={"stable_ids": ["sid-b", "sid-c", "sid-a"]}
    )
    assert put.status_code == 200, put.text
    assert _order(put.json()) == ["sid-b", "sid-c", "sid-a"]
    assert put.json()["previous_stable_ids"] == ["sid-c", "sid-a"]

    undo = client.put(
        f"/api/v1/playlists/{playlist_id}/sets/{set_id}/entries", json={"stable_ids": put.json()["previous_stable_ids"]}
    )
    assert _order(undo.json()) == ["sid-c", "sid-a"]
    assert _order(client.get(f"/api/v1/playlists/{playlist_id}/sets/{set_id}").json()) == ["sid-c", "sid-a"]


def test_unknown_ids_are_422_and_change_nothing(client: TestClient, playlist_id: str) -> None:
    """[if] an id is not in the playlist [then] create and replace answer 422 unknown_tracks naming it, [else stop]."""
    refused = client.post(
        f"/api/v1/playlists/{playlist_id}/sets", json={"name": "Hour", "stable_ids": ["sid-a", "nope"]}
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["error"] == "unknown_tracks"
    assert "nope" in refused.json()["detail"]["message"]
    assert client.get(f"/api/v1/playlists/{playlist_id}/sets").json()["sets"] == []

    set_id = client.post(
        f"/api/v1/playlists/{playlist_id}/sets", json={"name": "Hour", "stable_ids": ["sid-a"]}
    ).json()["id"]
    put = client.put(f"/api/v1/playlists/{playlist_id}/sets/{set_id}/entries", json={"stable_ids": ["nope"]})
    assert put.status_code == 422, put.text
    assert put.json()["detail"]["error"] == "unknown_tracks"
    assert _order(client.get(f"/api/v1/playlists/{playlist_id}/sets/{set_id}").json()) == ["sid-a"]


def test_replace_on_another_playlists_set_is_404(client: TestClient, playlist_id: str) -> None:
    """[if] the set id belongs to no set of this playlist [then] PUT entries answers 404, [else stop]."""
    assert (
        client.put(f"/api/v1/playlists/{playlist_id}/sets/999/entries", json={"stable_ids": ["sid-a"]}).status_code
        == 404
    )


def test_openapi_names_the_replace_route() -> None:
    """[if] the app's OpenAPI is built [then] PUT .../entries is replace_playlist_set_entries, [else stop]."""
    paths = create_app(mount_frontend=False).openapi()["paths"]
    assert (
        paths["/api/v1/playlists/{playlist_id}/sets/{set_id}/entries"]["put"]["operationId"]
        == "replace_playlist_set_entries"
    )
