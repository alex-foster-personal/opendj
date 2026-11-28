"""Schema v33 stores your own track field values beside the stored data (issue #7880).

[if] a database migrates [then] user values have a table and view, [else stop].
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from apps.engine_core.store import schema as store_schema
from apps.shared.state import migrations_v33
from apps.shared.state import schema as state_schema
from apps.shared.state.sync_tables import SPEC_BY_TABLE

pytestmark = pytest.mark.requirement("LIBM-16964")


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


def _names(conn: sqlite3.Connection, kind: str) -> set[str]:
    return {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = ?", (kind,))}


def test_v33_is_the_next_shared_and_engine_store_rung() -> None:
    assert state_schema.SCHEMA_VERSION == 34
    assert state_schema.MIGRATIONS[32] is migrations_v33._V33
    assert store_schema.SCHEMA_VERSION == 22
    assert "track_user_value" in state_schema.TABLES
    assert "track_effective" in state_schema.VIEWS
    assert SPEC_BY_TABLE["track_user_value"].pk == ("track_id", "field"), (
        "if track_user_value is not synced per (track, field) then broken"
    )


def test_a_v32_database_gains_the_table_view_and_write_guards(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    _ladder_to(path, 32)
    conn = sqlite3.connect(str(path))
    try:
        assert "track_user_value" not in _names(conn, "table")
        assert state_schema.apply_migrations(conn) == state_schema.SCHEMA_VERSION
        assert "track_user_value" in _names(conn, "table")
        assert "track_effective" in _names(conn, "view")
        assert set(migrations_v33.EXPECTED_TRIGGERS) <= _names(conn, "trigger")
        token = conn.execute("SELECT 1 FROM sync_write_tokens WHERE table_name = 'track_user_value'").fetchone()
        assert token is not None, "if a user value write does not move the digest token then broken"
        assert state_schema.apply_migrations(conn) == state_schema.SCHEMA_VERSION
    finally:
        conn.close()


def test_the_engine_store_creates_the_table_and_view(tmp_path: Path) -> None:
    conn = sqlite3.connect(str(tmp_path / "engine.db"))
    try:
        for statement in store_schema.ALL_DDL:
            conn.execute(statement)
        assert "track_user_value" in _names(conn, "table")
        assert "track_effective" in _names(conn, "view")
    finally:
        conn.close()


def test_a_field_outside_the_list_is_refused_by_the_table(tmp_path: Path) -> None:
    conn = sqlite3.connect(str(tmp_path / "state.db"))
    try:
        state_schema.apply_migrations(conn)
        conn.execute(
            "INSERT INTO tracks(stable_id, stable_id_tier, created_at, updated_at) VALUES ('t', 'inferred', 'x', 'x')"
        )
        for field in migrations_v33.USER_VALUE_FIELDS:
            conn.execute(
                "INSERT INTO track_user_value(track_id, field, value_json, set_at, set_by, created_at, updated_at) "
                "VALUES ('t', ?, '1', 'x', 'y', 'x', 'x')",
                (field,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO track_user_value(track_id, field, value_json, set_at, set_by, created_at, updated_at) "
                "VALUES ('t', 'rating', '5', 'x', 'y', 'x', 'x')"
            )
    finally:
        conn.close()
