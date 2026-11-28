"""LIBM-78b (issue #12316): bulk remove of the selected Missing Tracks rows, guarded at apply time.

[if] every selected row is still missing [then ⛔] all of them leave the library in one call.
[if] one selected row was relinked before apply [then ⛔] the whole batch is refused and nothing is removed.
[if] the bulk remove succeeds [then ⛔] the rows leave Missing Tracks and their playlists, and no file on disk changes.
[if] a selected row never had a missing-file status [then ⛔] the batch is refused with that id.

Real state.db through the real SqliteBackend and real tmp files (disk truth). rb_vendor.bulk_rb_meta is replaced
with {} so the scan never opens the developer's master.plain.db, as in tests/test_reconcile_route.py.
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
from apps.webui.server import rb_vendor
from apps.webui.server.app import create_app
from apps.webui.server.routes import playlist_write
from apps.webui.server.sqlite_backend import SqliteBackend

GONE_A = "t-gone-a-0123456789012345678901234567890"
GONE_B = "t-gone-b-0123456789012345678901234567890"
PRESENT = "t-present-012345678901234567890123456789"
URL = "/api/v1/reconcile/broken:remove"


@pytest.fixture
def audio_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "audio"
    folder.mkdir()
    (folder / "present.flac").write_bytes(b"fixture-audio")
    (folder / "found-again.flac").write_bytes(b"fixture-audio-2")
    return folder


@pytest.fixture
def db_path(tmp_path: Path, audio_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(rb_vendor, "bulk_rb_meta", lambda stable_ids, **_kwargs: {})
    path = tmp_path / "state.db"
    conn = state_db.open_rw(path)
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test-seed")
    try:
        for sid, name in ((GONE_A, "gone-a.flac"), (GONE_B, "gone-b.flac"), (PRESENT, "present.flac")):
            writer.upsert_track(
                stable_id=sid,
                stable_id_tier="inferred",
                title=name,
                artists=["Artist"],
                album=None,
                isrc=None,
                duration_ms=180_000,
                file_path=str(audio_dir / name),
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


def _deleted_ids(db_path: Path) -> set[str]:
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0] for row in conn.execute("SELECT stable_id FROM tracks WHERE deleted_at IS NOT NULL")}
    finally:
        conn.close()


def _disk(folder: Path) -> dict[str, int]:
    return {p.name: p.stat().st_mtime_ns for p in folder.iterdir()}


def _playlist_with(client: TestClient, stable_ids: list[str]) -> str:
    created = client.post("/api/v1/playlists", json={"name": "Warmup"})
    assert created.status_code == 201, created.text
    playlist_id = created.json()["playlist_id"]
    put = client.put(
        f"/api/v1/playlists/{playlist_id}/tracks",
        json={"stable_ids": stable_ids},
        headers={"If-Match": created.headers["ETag"]},
    )
    assert put.status_code == 200, put.text
    return playlist_id


def test_bulk_remove_takes_every_selected_missing_row(client: TestClient, db_path: Path) -> None:
    """[if] both selected rows are still missing [then] one call removes both and only both, [else stop]."""
    r = client.post(URL, json={"stable_ids": [GONE_B, GONE_A]})
    assert r.status_code == 200, r.text
    assert r.json()["removed"] == [GONE_B, GONE_A]
    assert _deleted_ids(db_path) == {GONE_A, GONE_B}


def test_bulk_remove_refuses_a_row_relinked_before_apply(client: TestClient, db_path: Path, audio_dir: Path) -> None:
    """[if] one selected row is relinked to a real file before apply [then] 409 names it and nothing is removed, [else stop]."""
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE tracks SET file_path = ? WHERE stable_id = ?", (str(audio_dir / "found-again.flac"), GONE_B))
    conn.commit()
    conn.close()
    r = client.post(URL, json={"stable_ids": [GONE_A, GONE_B]})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "not_missing"
    assert r.json()["detail"]["stable_ids"] == [GONE_B]
    assert _deleted_ids(db_path) == set()


def test_bulk_remove_success_empties_missing_tracks_and_leaves_files(
    client: TestClient, db_path: Path, audio_dir: Path
) -> None:
    """[if] the bulk remove succeeds [then] /reconcile/broken is empty, the playlist loses them and disk is unchanged, [else stop]."""
    playlist_id = _playlist_with(client, [GONE_A, PRESENT, GONE_B])
    before = _disk(audio_dir)
    r = client.post(URL, json={"stable_ids": [GONE_A, GONE_B, GONE_A]})
    assert r.status_code == 200, r.text
    assert r.json() == {"removed": [GONE_A, GONE_B], "playlist_ids": [playlist_id]}
    assert client.get("/api/v1/reconcile/broken").json()["total"] == 0
    assert client.get(f"/api/v1/playlists/{playlist_id}").json()["items"] == [PRESENT]
    assert _disk(audio_dir) == before


def test_bulk_remove_refuses_a_row_that_was_never_missing(client: TestClient, db_path: Path) -> None:
    """[if] the selection holds a present track or an unknown id [then] 409 lists both and nothing is removed, [else stop]."""
    r = client.post(URL, json={"stable_ids": [GONE_A, PRESENT, "t-no-such-track"]})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["stable_ids"] == [PRESENT, "t-no-such-track"]
    assert _deleted_ids(db_path) == set()
    assert client.post(URL, json={"stable_ids": []}).status_code == 422
