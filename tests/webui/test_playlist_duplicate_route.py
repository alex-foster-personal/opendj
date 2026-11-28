"""POST /playlists/{id}/duplicate keeps order and owns its membership (issue #12558, #15576).

[if] a duplicate loses source order, shares membership rows, or a missing source is not a clean 404 [then] fail, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.shared.state.events import FakeEventBus
from apps.shared.state.writer import StateWriter
from apps.webui.server.app import create_app
from apps.webui.server.routes import playlist_write
from apps.webui.server.sqlite_backend import SqliteBackend

A, B, C, D = "t-a", "t-b", "t-c", "t-d"


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "state.db"
    conn = state_db.open_rw(path)
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test-seed")
    try:
        for i, sid in enumerate((A, B, C, D), start=1):
            writer.upsert_track(
                stable_id=sid,
                stable_id_tier="inferred",
                title=f"Track {i}",
                artists=[f"Artist {i}"],
                album=None,
                isrc=None,
                duration_ms=180_000 + i,
                file_path=None,
            )
    finally:
        writer.close()
        conn.close()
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


def _source(client: TestClient) -> str:
    created = client.post("/api/v1/playlists", json={"name": "Warmup"})
    assert created.status_code == 201, created.text
    pid = created.json()["playlist_id"]
    put = client.put(
        f"/api/v1/playlists/{pid}/tracks",
        json={"stable_ids": [A, B, C]},
        headers={"If-Match": created.headers["ETag"]},
    )
    assert put.status_code == 200, put.text
    return pid


def _members(client: TestClient, pid: str) -> list[tuple[str, str]]:
    """(stable_id, item_id) per membership row, in playlist order."""
    resp = client.get(f"/api/v1/playlists/{pid}")
    assert resp.status_code == 200, resp.text
    return [(row["stable_id"], row["item_id"]) for row in resp.json()["tracks"]]


def _duplicate(client: TestClient, pid: str):
    return client.post(f"/api/v1/playlists/{pid}/duplicate", json={})


def test_duplicate_keeps_order_under_new_item_ids(client: TestClient) -> None:
    """[if] a playlist of A, B, C is duplicated [then] 201 with an ETag and the copy lists A, B, C under new item ids, [else stop]."""
    source = _source(client)
    resp = _duplicate(client, source)
    assert resp.status_code == 201, resp.text
    assert resp.headers.get("ETag")
    copy = resp.json()["playlist_id"]
    assert copy != source

    source_rows = _members(client, source)
    copy_rows = _members(client, copy)
    assert [sid for sid, _ in copy_rows] == [A, B, C]
    assert {iid for _, iid in copy_rows}.isdisjoint({iid for _, iid in source_rows})


def test_editing_the_copy_leaves_the_source_alone(client: TestClient) -> None:
    """[if] the copy loses B and gains D [then] the source still lists A, B, C and the copy A, C, D, [else stop]."""
    source = _source(client)
    copy = _duplicate(client, source).json()["playlist_id"]
    b_item = dict(_members(client, copy))[B]

    removed = client.post(f"/api/v1/playlists/{copy}/items:remove", json={"item_ids": [b_item]})
    assert removed.status_code == 200, removed.text
    added = client.post(f"/api/v1/playlists/{copy}/items:add", json={"stable_ids": [D]})
    assert added.status_code in (200, 201), added.text

    assert [sid for sid, _ in _members(client, source)] == [A, B, C]
    assert [sid for sid, _ in _members(client, copy)] == [A, C, D]


def test_duplicating_a_missing_playlist_is_404_and_creates_nothing(client: TestClient) -> None:
    """[if] duplicate names a playlist that does not exist [then] 404 not_found and no playlist appears, [else stop]."""
    before = client.get("/api/v1/playlists")
    assert before.status_code == 200, before.text

    resp = _duplicate(client, "no-such-playlist")

    assert resp.status_code == 404, resp.text
    # The problem-details envelope carries the error code as `error`.
    assert resp.json()["error"] == "not_found"
    assert client.get("/api/v1/playlists").json() == before.json()
