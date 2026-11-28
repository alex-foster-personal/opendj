"""Pre-v7 state.db readers: search, ingest coverage, crate_sync (issue #730)."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.shared.state.writer import StateWriter
from apps.webui import crate_sync
from apps.webui.server import search_index
from apps.webui.server.routes import ingest as ingest_mod
from apps.webui.server.routes.ingest_job import tracks_on_disk
from apps.webui.soft_deletes import has_soft_deletes
from tests.webui.pre_v7_state import (
    PLAYLIST_ID,
    PLAYLIST_NAME,
    TRACK_STABLE_ID,
    assert_no_deleted_at_column,
    build_pre_v7_state_db,
)


@pytest.fixture
def pre_v7_path(tmp_path: Path) -> Path:
    path = tmp_path / "state" / "state.db"
    build_pre_v7_state_db(path)
    conn = sqlite3.connect(path)
    try:
        for table in ("tracks", "playlists", "playlist_memberships"):
            assert_no_deleted_at_column(conn, table)
        membership_columns = {row[1] for row in conn.execute("PRAGMA table_info(playlist_memberships)")}
        assert "order_key" not in membership_columns
        version = conn.execute("SELECT MAX(version) FROM schema_meta").fetchone()[0]
        assert version == 6
    finally:
        conn.close()
    return path


def test_has_soft_deletes_false_on_v6(pre_v7_path: Path) -> None:
    conn = sqlite3.connect(pre_v7_path)
    try:
        assert has_soft_deletes(conn, "tracks") is False
        assert has_soft_deletes(conn, "playlists") is False
        assert has_soft_deletes(conn, "playlist_memberships") is False
        with pytest.raises(ValueError, match="unsupported table"):
            has_soft_deletes(conn, "sync_policies")
    finally:
        conn.close()


def test_search_read_source_and_search_on_v6(pre_v7_path: Path, tmp_path: Path) -> None:
    tracks, _eav = search_index._read_source(pre_v7_path)
    assert tracks[0]["stable_id"] == TRACK_STABLE_ID

    index_path = tmp_path / "search-index.sqlite"
    hits, total = search_index.search(pre_v7_path, "Time", limit=10, index_db_path=index_path)
    assert total == 1
    assert hits[0][0] == TRACK_STABLE_ID


def test_tracks_on_disk_on_v6(pre_v7_path: Path) -> None:
    on_disk, unreachable = tracks_on_disk(lambda: sqlite3.connect(pre_v7_path))
    assert on_disk == []
    assert unreachable == 1


def test_get_coverage_on_v6(pre_v7_path: Path, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(ingest_mod, "CONFIG_PATH", tmp_path / "ingest-config.json")
    monkeypatch.setattr(ingest_mod, "INGEST_INBOX", tmp_path / "_ingest")
    monkeypatch.setattr(ingest_mod, "VOCAL_CACHE_DIR", tmp_path / "vocal-cache")
    monkeypatch.setattr(ingest_mod, "LYRICS_CACHE_DIR", tmp_path / "lyrics-cache")
    monkeypatch.setattr(ingest_mod, "DEFAULT_STEMS_DIR", tmp_path / "stems")
    monkeypatch.setattr(ingest_mod, "open_ro", lambda: sqlite3.connect(pre_v7_path))

    app = FastAPI()
    app.include_router(ingest_mod.router, prefix="/api/v1")
    client = TestClient(app)
    response = client.get("/api/v1/ingest/coverage")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total_tracks"] == 1
    assert payload["unreachable"] == 1


def test_crate_sync_playlist_lookup_on_v6(pre_v7_path: Path) -> None:
    conn = sqlite3.connect(pre_v7_path)
    try:
        traced_sql: list[str] = []

        def _trace(sql: str) -> None:
            traced_sql.append(sql)

        conn.set_trace_callback(_trace)
        assert crate_sync._playlist_stable_ids(conn, PLAYLIST_NAME) == (TRACK_STABLE_ID,)
        assert not any("order_key" in statement for statement in traced_sql)
        with pytest.raises(RuntimeError, match="unknown playlist"):
            crate_sync._playlist_stable_ids(conn, "Missing Set")
    finally:
        conn.close()


def test_crate_sync_playlist_lookup_orders_by_position_on_v6(pre_v7_path: Path) -> None:
    """A real v6 file without ``order_key`` returns members in ``position`` order, never naming the column."""
    conn = sqlite3.connect(pre_v7_path)
    try:
        for sid, title, position in (("sid-a", "Alpha", 2), ("sid-z", "Zulu", 1)):
            conn.execute(
                "INSERT INTO tracks (stable_id, stable_id_tier, title, artists_json, "
                "album, isrc, duration_ms, file_path, content_hash, created_at, updated_at) "
                "VALUES (?, 'inferred', ?, '[]', NULL, NULL, NULL, ?, NULL, ?, ?)",
                (sid, title, f"/music/{sid}.mp3", "2026-04-17T10:00:00Z", "2026-04-17T10:00:00Z"),
            )
            conn.execute(
                "INSERT INTO playlist_memberships (playlist_id, stable_id, position) VALUES (?, ?, ?)",
                (PLAYLIST_ID, sid, position),
            )
        conn.commit()
        membership_columns = {row[1] for row in conn.execute("PRAGMA table_info(playlist_memberships)")}
        assert "order_key" not in membership_columns

        traced_sql: list[str] = []

        def _trace(sql: str) -> None:
            """Record every statement sqlite runs on this connection."""
            traced_sql.append(sql)

        conn.set_trace_callback(_trace)
        # position order differs from both insert (rowid) order and stable_id order.
        assert crate_sync._playlist_stable_ids(conn, PLAYLIST_NAME) == (TRACK_STABLE_ID, "sid-z", "sid-a")
        conn.set_trace_callback(None)
        assert not any("order_key" in statement for statement in traced_sql)
        member_reads = [s for s in traced_sql if "FROM playlist_memberships" in s]
        assert member_reads
        assert all(s.rstrip().endswith("ORDER BY position") for s in member_reads)
    finally:
        conn.close()


def _build_keyed_v13_state(path: Path, members: tuple[tuple[str, str], ...]) -> None:
    """Write a current-schema state.db whose "Keyed Set" members get positions in tuple order."""
    conn = state_db.open_rw(path)
    writer = StateWriter(conn, actor="crate-sync-order-key")
    try:
        for sid, _key in members:
            writer.upsert_track(
                stable_id=sid,
                stable_id_tier="inferred",
                title=sid,
                artists=[],
                album=None,
                isrc=None,
                duration_ms=None,
                file_path=f"/music/{sid}.mp3",
            )
        writer.insert_playlist(
            playlist_id="pl-keyed",
            name="Keyed Set",
            vendor="rekordbox",
            vendor_pl_id="rb-keyed",
        )
        writer.insert_playlist_memberships(
            "pl-keyed",
            [(f"item-{sid}", sid, key) for sid, key in members],
        )
    finally:
        writer.close()
        conn.close()


def test_crate_sync_playlist_lookup_orders_by_order_key_on_v13(
    tmp_path: Path,
) -> None:
    """[if] v13 position and order_key orders differ [then] crate_sync follows order_key, [else stop]."""
    path = tmp_path / "state.db"
    _build_keyed_v13_state(path, (("sid-a", "zzzzzzzz"), ("sid-b", "aaaaaaaa")))

    ro = sqlite3.connect(path)
    try:
        traced_sql: list[str] = []

        def _trace(sql: str) -> None:
            traced_sql.append(sql)

        ro.set_trace_callback(_trace)
        assert crate_sync._playlist_stable_ids(ro, "Keyed Set") == (
            "sid-b",
            "sid-a",
        )
        assert any("order_key" in statement for statement in traced_sql)
    finally:
        ro.close()


def test_crate_sync_null_order_key_falls_back_to_padded_position_on_v13(
    tmp_path: Path,
) -> None:
    """[if] a v13 order_key value is NULL [then] that row sorts by its padded position, never dropped, [else stop]."""
    path = tmp_path / "state.db"
    _build_keyed_v13_state(
        path,
        # "0" is a prefix of every padded position, so it sorts before sid-b's
        # fallback; plain ORDER BY order_key would put the NULL row first instead.
        (("sid-a", "zzzzzzzz"), ("sid-b", "placeholder"), ("sid-c", "0")),
    )
    rw = sqlite3.connect(path)
    try:
        rw.execute("UPDATE playlist_memberships SET order_key = NULL WHERE stable_id = 'sid-b'")
        rw.commit()
        positions = dict(rw.execute("SELECT stable_id, position FROM playlist_memberships"))
    finally:
        rw.close()
    assert positions["sid-a"] < positions["sid-b"] < positions["sid-c"]

    ro = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        # NULL key -> printf('%08d', position) sorts between "0" and "zzzzzzzz".
        # Position order would give a, b, c; NULL-first order would give b, c, a.
        assert crate_sync._playlist_stable_ids(ro, "Keyed Set") == (
            "sid-c",
            "sid-b",
            "sid-a",
        )
    finally:
        ro.close()


def test_crate_sync_ordering_follows_columns_when_schema_version_disagrees(
    pre_v7_path: Path,
) -> None:
    """[if] schema_meta and the real columns disagree [then] crate sync orders by the columns, [else stop]."""
    conn = sqlite3.connect(pre_v7_path)
    try:
        conn.execute("INSERT INTO schema_meta(version, applied_at) VALUES (13, 'stamped')")
        conn.commit()
        traced_sql: list[str] = []
        conn.set_trace_callback(traced_sql.append)
        assert crate_sync._playlist_stable_ids(conn, PLAYLIST_NAME) == (TRACK_STABLE_ID,)
        assert not any("order_key" in statement for statement in traced_sql)
    finally:
        conn.close()

    conn = sqlite3.connect(pre_v7_path)
    try:
        conn.execute("DELETE FROM schema_meta WHERE version > 6")
        conn.execute("ALTER TABLE playlist_memberships ADD COLUMN order_key TEXT")
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, title, artists_json, created_at, updated_at) "
            "VALUES ('sid-new', 'inferred', 'New', '[]', 'x', 'x')"
        )
        conn.execute(
            "INSERT INTO playlist_memberships (playlist_id, stable_id, position, order_key) "
            "SELECT playlist_id, 'sid-new', 1, 'a' FROM playlists WHERE name = ?",
            (PLAYLIST_NAME,),
        )
        conn.execute("UPDATE playlist_memberships SET order_key = 'z' WHERE stable_id = ?", (TRACK_STABLE_ID,))
        conn.commit()
        assert conn.execute("SELECT MAX(version) FROM schema_meta").fetchone()[0] == 6
        assert crate_sync._playlist_stable_ids(conn, PLAYLIST_NAME) == ("sid-new", TRACK_STABLE_ID)
    finally:
        conn.close()


def test_crate_sync_collect_plan_on_v6(pre_v7_path: Path, tmp_path: Path) -> None:
    crate_root = tmp_path / "crate"
    crate_root.mkdir()
    user_maps = (("/Users/dev", str(crate_root / "Contents")),)

    for playlist in (PLAYLIST_NAME, None):
        plan = crate_sync.collect_plan(
            state_db=pre_v7_path,
            master_db=None,
            crate_root=crate_root,
            user_maps=user_maps,
            playlist=playlist,
        )
        assert plan.skipped_absent == 1


def test_soft_deletes_filter_after_v7_migration(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "state-v6.db"
    build_pre_v7_state_db(source)
    migrated = tmp_path / "state-v7.db"
    shutil.copy2(source, migrated)
    state_db.open_rw(migrated).close()

    conn = sqlite3.connect(migrated)
    try:
        assert has_soft_deletes(conn, "tracks") is True
        tombstone = "2026-04-17T11:00:00.000000Z"
        conn.execute(
            "UPDATE tracks SET deleted_at = ? WHERE stable_id = ?",
            (tombstone, TRACK_STABLE_ID),
        )
        conn.execute(
            "UPDATE playlists SET deleted_at = ? WHERE playlist_id = ?",
            (tombstone, "pl-old"),
        )
        conn.commit()
    finally:
        conn.close()

    tracks, _eav = search_index._read_source(migrated)
    assert not any(row["stable_id"] == TRACK_STABLE_ID for row in tracks)

    index_path = tmp_path / "search-index.sqlite"
    hits, total = search_index.search(migrated, "Time", limit=10, index_db_path=index_path)
    assert total == 0
    assert hits == []

    conn = sqlite3.connect(migrated)
    try:
        with pytest.raises(RuntimeError, match="unknown playlist"):
            crate_sync._playlist_stable_ids(conn, PLAYLIST_NAME)
    finally:
        conn.close()

    monkeypatch_conn = migrated
    on_disk, unreachable = tracks_on_disk(lambda: sqlite3.connect(monkeypatch_conn))
    assert on_disk == []
    assert unreachable == 0

    monkeypatch.setattr(ingest_mod, "CONFIG_PATH", tmp_path / "ingest-config.json")
    monkeypatch.setattr(ingest_mod, "INGEST_INBOX", tmp_path / "_ingest")
    monkeypatch.setattr(ingest_mod, "VOCAL_CACHE_DIR", tmp_path / "vocal-cache")
    monkeypatch.setattr(ingest_mod, "LYRICS_CACHE_DIR", tmp_path / "lyrics-cache")
    monkeypatch.setattr(ingest_mod, "DEFAULT_STEMS_DIR", tmp_path / "stems")
    monkeypatch.setattr(ingest_mod, "open_ro", lambda: sqlite3.connect(migrated))

    app = FastAPI()
    app.include_router(ingest_mod.router, prefix="/api/v1")
    client = TestClient(app)
    response = client.get("/api/v1/ingest/coverage")
    assert response.status_code == 200
    assert response.json()["total_tracks"] == 0

    plan = crate_sync.collect_plan(
        state_db=migrated,
        master_db=None,
        crate_root=tmp_path / "crate",
        user_maps=(("/Users/dev", str(tmp_path / "crate" / "Contents")),),
        playlist=None,
    )
    assert plan.skipped_absent == 0
