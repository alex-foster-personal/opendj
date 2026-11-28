"""Endpoint regression: tombstone remove, re-add, and duplicate add policy.

[if] membership rows are added, removed or re-added over HTTP [then] tombstones
do not block re-add and duplicates get distinct item ids, [else stop].
"""

from __future__ import annotations

import sqlite3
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

STABLE_ID = "t-001"


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "state.db"
    conn = state_db.open_rw(path)
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test-seed")
    try:
        writer.upsert_track(
            stable_id=STABLE_ID,
            stable_id_tier="inferred",
            title="Track one",
            artists=["Artist"],
            album=None,
            isrc=None,
            duration_ms=180_000,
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


def _create(client: TestClient) -> str:
    r = client.post("/api/v1/playlists", json={"name": "Membership tombstone"})
    assert r.status_code == 201, r.text
    return r.json()["playlist_id"]


def _add(client: TestClient, pid: str, stable_ids: list[str]) -> dict:
    r = client.post(
        f"/api/v1/playlists/{pid}/items:add",
        json={"stable_ids": stable_ids},
    )
    assert r.status_code == 200, r.text
    return r.json()


def _live_rows(db_path: Path, playlist_id: str) -> list[tuple]:
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(
            "SELECT item_id, stable_id, deleted_at FROM playlist_memberships "
            "WHERE playlist_id=? AND deleted_at IS NULL "
            "ORDER BY COALESCE(order_key, printf('%08d', position)), position",
            (playlist_id,),
        ).fetchall()
    finally:
        conn.close()


def _row_by_item(db_path: Path, playlist_id: str, item_id: str) -> tuple:
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT item_id, stable_id, deleted_at FROM playlist_memberships WHERE playlist_id=? AND item_id=?",
            (playlist_id, item_id),
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    return row


@pytest.mark.requirement("LIBM-21")
@pytest.mark.requirement("LIBM-08")
def test_tombstone_remove_does_not_block_later_add(client: TestClient, db_path: Path) -> None:
    """[if] a live membership is removed by item id [then] a later add succeeds, [else stop]."""
    pid = _create(client)
    added = _add(client, pid, [STABLE_ID])["added"]
    original_item = added[0]["item_id"]
    r_rm = client.post(
        f"/api/v1/playlists/{pid}/items:remove",
        json={"item_ids": [original_item]},
    )
    assert r_rm.status_code == 200, r_rm.text
    tombstone = _row_by_item(db_path, pid, original_item)
    assert tombstone[2] is not None
    assert _live_rows(db_path, pid) == []
    r_add = client.post(
        f"/api/v1/playlists/{pid}/items:add",
        json={"stable_ids": [STABLE_ID]},
    )
    assert r_add.status_code == 200, r_add.text
    assert _row_by_item(db_path, pid, original_item)[2] is not None


@pytest.mark.requirement("LIBM-08")
def test_readd_after_remove_gets_new_membership_row(client: TestClient, db_path: Path) -> None:
    """[if] the same track is added after removal [then] it gets a new item id row, [else stop]."""
    pid = _create(client)
    original_item = _add(client, pid, [STABLE_ID])["added"][0]["item_id"]
    assert (
        client.post(
            f"/api/v1/playlists/{pid}/items:remove",
            json={"item_ids": [original_item]},
        ).status_code
        == 200
    )
    body = _add(client, pid, [STABLE_ID])
    new_item = body["added"][0]["item_id"]
    assert new_item != original_item
    live = _live_rows(db_path, pid)
    assert len(live) == 1
    assert live[0][0] == new_item
    assert live[0][1] == STABLE_ID


@pytest.mark.requirement("LIBM-03")
def test_duplicate_live_adds_create_distinct_membership_rows(client: TestClient, db_path: Path) -> None:
    """[if] two live duplicate add requests are made [then] each gets its own item id, [else stop]."""
    pid = _create(client)
    first_item = _add(client, pid, [STABLE_ID])["added"][0]["item_id"]
    second_item = _add(client, pid, [STABLE_ID])["added"][0]["item_id"]
    assert first_item != second_item
    live = _live_rows(db_path, pid)
    assert len(live) == 2
    assert {row[0] for row in live} == {first_item, second_item}
    assert all(row[1] == STABLE_ID for row in live)
