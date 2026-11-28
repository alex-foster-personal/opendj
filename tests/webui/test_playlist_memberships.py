"""LIBM-22 slice-move boundary regressions (issue #13010, spec 017b5a6f Goal).

[if] slice-move boundary ACs lack HTTP proof [then] fail, [else stop].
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

TRACK_IDS: list[str] = ["t-001", "t-002", "t-003", "t-004", "t-005", "t-006"]

pytestmark = pytest.mark.requirement("LIBM-22")


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "state.db"
    conn = state_db.open_rw(path)
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test-seed")
    try:
        for i, sid in enumerate(TRACK_IDS, start=1):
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


def _create(client: TestClient, name: str = "Slice bounds") -> tuple[dict, str]:
    r = client.post("/api/v1/playlists", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json(), r.headers["ETag"]


def _put_tracks(client: TestClient, pid: str, etag: str, ids: list[str]) -> str:
    r = client.put(
        f"/api/v1/playlists/{pid}/tracks",
        json={"stable_ids": ids},
        headers={"If-Match": etag},
    )
    assert r.status_code == 200, r.text
    return r.headers["ETag"]


def _move(client: TestClient, pid: str, etag: str, body: dict):
    return client.post(
        f"/api/v1/playlists/{pid}/items:move",
        json=body,
        headers={"If-Match": etag},
    )


def _live_item_ids(client: TestClient, pid: str) -> list[str]:
    detail = client.get(f"/api/v1/playlists/{pid}")
    assert detail.status_code == 200, detail.text
    return [t["item_id"] for t in detail.json()["tracks"]]


def _live_stable_order(client: TestClient, pid: str) -> list[str]:
    detail = client.get(f"/api/v1/playlists/{pid}")
    assert detail.status_code == 200, detail.text
    return detail.json()["items"]


def dump_members(db_path: Path, playlist_id: str) -> dict[str, tuple]:
    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            "SELECT item_id, stable_id, position, order_key, updated_at, "
            "origin_device_id, deleted_at FROM playlist_memberships "
            "WHERE playlist_id=? ORDER BY item_id",
            (playlist_id,),
        ).fetchall()
        return {row[0]: row for row in rows}
    finally:
        conn.close()


def _relative_order(ids: list[str], keep: set[str]) -> list[str]:
    return [item_id for item_id in ids if item_id in keep]


def test_empty_slice_bounds_rejected_without_order_change(
    client: TestClient,
    db_path: Path,
) -> None:
    """[if] move has no range_length or range_end [then] 422 rejects with order unchanged, [else stop]."""
    body, etag = _create(client)
    pid = body["playlist_id"]
    etag = _put_tracks(client, pid, etag, TRACK_IDS)
    before_members = dump_members(db_path, pid)
    order_before = _live_item_ids(client, pid)
    stable_before = _live_stable_order(client, pid)
    ids = list(order_before)
    r = _move(
        client,
        pid,
        etag,
        {"range_start": ids[0], "after_item_id": ids[-1]},
    )
    assert r.status_code == 422, r.text
    err = r.json()
    assert err.get("error") == "invalid_patch" or "range_length" in str(err.get("detail", ""))
    assert dump_members(db_path, pid) == before_members
    assert _live_item_ids(client, pid) == order_before
    assert _live_stable_order(client, pid) == stable_before


def test_zero_range_length_rejected_without_order_change(
    client: TestClient,
    db_path: Path,
) -> None:
    """[if] move requests range_length 0 [then] 422 rejects with order unchanged, [else stop]."""
    body, etag = _create(client)
    pid = body["playlist_id"]
    etag = _put_tracks(client, pid, etag, TRACK_IDS[:4])
    before_members = dump_members(db_path, pid)
    order_before = _live_item_ids(client, pid)
    ids = list(order_before)
    r = _move(
        client,
        pid,
        etag,
        {
            "range_start": ids[0],
            "range_length": 0,
            "after_item_id": ids[-1],
        },
    )
    assert r.status_code == 422, r.text
    assert dump_members(db_path, pid) == before_members
    assert _live_item_ids(client, pid) == order_before


def test_destination_outside_playlist_rejected_without_order_change(
    client: TestClient,
    db_path: Path,
) -> None:
    """[if] after_item_id is not in the playlist [then] 404 rejects with order unchanged, [else stop]."""
    body, etag = _create(client)
    pid = body["playlist_id"]
    etag = _put_tracks(client, pid, etag, TRACK_IDS[:4])
    before_members = dump_members(db_path, pid)
    order_before = _live_item_ids(client, pid)
    stable_before = _live_stable_order(client, pid)
    ids = list(order_before)
    r = _move(
        client,
        pid,
        etag,
        {
            "range_start": ids[0],
            "range_length": 1,
            "range_end": ids[0],
            "after_item_id": "00000000000000000000000000000000",
        },
    )
    assert r.status_code == 404, r.text
    assert r.json()["error"] == "not_found"
    assert dump_members(db_path, pid) == before_members
    assert _live_item_ids(client, pid) == order_before
    assert _live_stable_order(client, pid) == stable_before


def test_valid_slice_move_keeps_unaffected_relative_order(
    client: TestClient,
    db_path: Path,
) -> None:
    """[if] a valid slice move succeeds [then] other members keep relative order, [else stop]."""
    body, etag = _create(client)
    pid = body["playlist_id"]
    etag = _put_tracks(client, pid, etag, TRACK_IDS)
    ids = _live_item_ids(client, pid)
    moved = {ids[1], ids[2]}
    unaffected = set(ids) - moved
    rel_before = _relative_order(ids, unaffected)
    r = _move(
        client,
        pid,
        etag,
        {
            "range_start": ids[1],
            "range_length": 2,
            "range_end": ids[2],
            "after_item_id": ids[-1],
        },
    )
    assert r.status_code == 200, r.text
    ids_after = _live_item_ids(client, pid)
    assert _relative_order(ids_after, unaffected) == rel_before
    assert set(ids_after) == set(ids)
