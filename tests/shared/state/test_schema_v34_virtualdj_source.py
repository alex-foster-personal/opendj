"""Schema v34 lets ``track_fields.source`` hold 'virtualdj' (issue #15951, DJIMPORT-10056b).

[if] a database migrates [then] VirtualDJ fields can be stored under their own label, [else stop].
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

from apps.engine_core.store import schema as store_schema
from apps.shared.state import migrations_v21, migrations_v34
from apps.shared.state import schema as state_schema
from apps.shared.state.types import SOURCES

pytestmark = pytest.mark.requirement("DJIMPORT-10056b")

_COLUMNS = (
    "stable_id, field_name, value_json, source, confidence, modified_at, updated_at, origin_device_id, deleted_at"
)
_ROWS = (
    ("sid-1", "bpm", "120.0", "rekordbox", 0.9, "t1", "t1", None, None),
    ("sid-1", "key", '"8A"', "manual", None, "t2", "t2", "dev-a", None),
    ("sid-1", "genre", '"House"', "serato", None, "t3", "t3", None, "t4"),
)
_CHECK_RE = re.compile(r"source\s+TEXT NOT NULL CHECK \(source IN\s*\(([^)]*)\)\)")


def _ladder_to(path: Path, version: int) -> None:
    conn = sqlite3.connect(str(path))
    state_schema._ensure_meta(conn)
    for step_index in range(version):
        for statement in state_schema.MIGRATIONS[step_index]:
            conn.execute(statement)
        conn.execute(
            "INSERT INTO schema_meta(version, applied_at) VALUES (?, 'then')",
            (step_index + 1,),
        )
    conn.commit()
    conn.close()


def _seed_v33(path: Path) -> None:
    _ladder_to(path, 33)
    conn = sqlite3.connect(str(path))
    conn.execute(
        "INSERT INTO tracks(stable_id, stable_id_tier, title, created_at, updated_at) "
        "VALUES ('sid-1', 'inferred', 'One', 't', 't')"
    )
    conn.execute("INSERT INTO track_availability(stable_id, state, checked_at) VALUES ('sid-1', 'present', 't')")
    conn.executemany(f"INSERT INTO track_fields({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", _ROWS)
    conn.commit()
    conn.close()


def _rows(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    return conn.execute(f"SELECT {_COLUMNS} FROM track_fields ORDER BY field_name").fetchall()


def _check_sources(ddl: str) -> set[str]:
    match = _CHECK_RE.search(ddl)
    assert match is not None, f"no source CHECK in {ddl!r}"
    return {item.strip().strip("'") for item in match.group(1).split(",")}


def _insert(conn: sqlite3.Connection, source: str) -> None:
    conn.execute(
        "INSERT INTO track_fields(stable_id, field_name, value_json, source, modified_at) "
        "VALUES ('sid-1', 'rating', '4', ?, 't5')",
        (source,),
    )


def _token(conn: sqlite3.Connection) -> bytes:
    return conn.execute("SELECT token FROM sync_write_tokens WHERE table_name = 'track_fields'").fetchone()[0]


def test_v34_is_the_next_state_rung() -> None:
    """[if] the ladder is read [then] v34 is the virtualdj rung and the engine store stays at 22, [else stop]."""
    assert state_schema.SCHEMA_VERSION == 34
    assert state_schema.MIGRATIONS[33] is migrations_v34._V34
    assert store_schema.SCHEMA_VERSION == 22
    assert store_schema.LEGACY_SHARED_STATE_VERSION == 34


def test_v33_db_with_rows_migrates_and_keeps_every_row(tmp_path: Path) -> None:
    """[if] a v33 db with track_fields rows migrates [then] it reaches v34 with every row, view and trigger, [else stop]."""
    path = tmp_path / "state.db"
    _seed_v33(path)
    conn = sqlite3.connect(str(path))
    try:
        before = _rows(conn)
        assert state_schema.apply_migrations(conn) == 34
        assert _rows(conn) == before, "if the rebuild loses a row or a column then broken"
        live = conn.execute("SELECT field_name FROM track_fields_available ORDER BY field_name").fetchall()
        assert live == [("bpm",), ("key",)], "if track_fields_available is lost then broken"
        effective = conn.execute("SELECT field_name FROM track_effective WHERE stable_id = 'sid-1'").fetchall()
        assert ("bpm",) in effective, "if track_effective is lost then broken"
        for event in migrations_v21.WRITE_EVENTS:
            name = migrations_v21.trigger_name("track_fields", event)
            stored = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?", (name,)
            ).fetchone()
            assert stored == (migrations_v21.trigger_sql("track_fields", event),), f"if {name} drifts then broken"
        assert state_schema.apply_migrations(conn) == 34
    finally:
        conn.close()


def test_v34_accepts_virtualdj_and_still_rejects_unknown(tmp_path: Path) -> None:
    """[if] a v34 db takes a virtualdj and an unknown source [then] virtualdj inserts and the unknown fails, [else stop]."""
    path = tmp_path / "state.db"
    _seed_v33(path)
    conn = sqlite3.connect(str(path))
    try:
        state_schema.apply_migrations(conn)
        _insert(conn, "virtualdj")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO track_fields(stable_id, field_name, value_json, source, modified_at) "
                "VALUES ('sid-1', 'comments', '\"x\"', 'nope', 't6')"
            )
    finally:
        conn.close()


def test_v34_source_check_matches_types_sources(tmp_path: Path) -> None:
    """[if] the state CHECK, the engine store mirror and SOURCES are compared [then] they list the same sources, [else stop]."""
    path = tmp_path / "state.db"
    _ladder_to(path, 34)
    conn = sqlite3.connect(str(path))
    try:
        (ddl,) = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'track_fields'").fetchone()
    finally:
        conn.close()
    assert _check_sources(ddl) == set(SOURCES)
    assert set(migrations_v34.TRACK_FIELDS_SOURCES) == set(SOURCES)
    engine_ddl = next(s for s in store_schema.ALL_DDL if "CREATE TABLE IF NOT EXISTS track_fields (" in s)
    assert _check_sources(engine_ddl) == set(SOURCES), "if the engine store mirror drifts from SOURCES then broken"


def test_v34_write_bumps_track_fields_token(tmp_path: Path) -> None:
    """[if] a v34 db gets a track_fields write [then] the track_fields write token moves, [else stop]."""
    path = tmp_path / "state.db"
    _seed_v33(path)
    conn = sqlite3.connect(str(path))
    try:
        state_schema.apply_migrations(conn)
        before = _token(conn)
        _insert(conn, "virtualdj")
        assert _token(conn) != before, "if a track_fields write does not move the digest token then broken"
    finally:
        conn.close()
