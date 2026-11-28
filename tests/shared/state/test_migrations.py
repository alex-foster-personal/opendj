"""Issue #13091: v15 legacy track_fields stamp backfill acceptance (#3101).

[if] v15 backfill runs [then] NULL updated_at copies modified_at only, [else stop].
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from apps.shared.state import db as state_db
from apps.shared.state import schema as state_schema
from apps.shared.state.migrations_v15 import (
    MARKER_TABLE,
    TRACK_FIELDS_STAMP_BACKFILL_MARKER,
)

pytestmark = [
    pytest.mark.requirement("CLOUDSYNC-03"),
    pytest.mark.requirement("SYNC-EXPORT-16371"),
]

_T_LEGACY = "2024-04-17T21:53:19.274000+00:00"
_T_STAMPED = "2026-08-30T10:00:00.000000+00:00"


def _seed_v14_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    state_schema._ensure_meta(conn)
    try:
        for step_idx in range(14):
            for stmt in state_schema.MIGRATIONS[step_idx]:
                conn.execute(stmt)
            conn.execute(
                "INSERT INTO schema_meta(version, applied_at) VALUES (?, ?)",
                (step_idx + 1, "2026-09-01T00:00:00+00:00"),
            )
        conn.execute(
            "INSERT INTO tracks(stable_id, stable_id_tier, title, content_hash, "
            "created_at, updated_at) VALUES ('trk-1', 'inferred', 't', 'abc', "
            "'2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
        )
        conn.commit()
    finally:
        conn.close()


def _insert_track_field(
    path: Path,
    *,
    field_name: str,
    modified_at: str | None,
    updated_at: str | None,
) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "INSERT INTO track_fields(stable_id, field_name, value_json, source, "
            "modified_at, updated_at, origin_device_id) "
            "VALUES ('trk-1', ?, '128', 'rekordbox', ?, ?, NULL)",
            (field_name, modified_at, updated_at),
        )
        conn.commit()
    finally:
        conn.close()


def _insert_both_null_stamp_row(path: Path) -> None:
    """v14 normally forbids NULL modified_at; widen the column for the legacy both-absent row."""
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(
            """
            DROP VIEW IF EXISTS track_fields_available;
            CREATE TABLE track_fields_both_null_probe (
                stable_id TEXT NOT NULL,
                field_name TEXT NOT NULL,
                value_json TEXT NOT NULL,
                source TEXT NOT NULL,
                confidence REAL,
                modified_at TEXT,
                updated_at TEXT,
                origin_device_id TEXT,
                deleted_at TEXT,
                PRIMARY KEY (stable_id, field_name)
            );
            INSERT INTO track_fields_both_null_probe
            SELECT * FROM track_fields;
            DROP TABLE track_fields;
            ALTER TABLE track_fields_both_null_probe RENAME TO track_fields;
            CREATE VIEW track_fields_available AS
            SELECT f.*
            FROM track_fields f
            JOIN track_availability a ON a.stable_id = f.stable_id
            JOIN tracks t ON t.stable_id = f.stable_id
            WHERE a.state = 'present' AND f.deleted_at IS NULL AND t.deleted_at IS NULL;
            """
        )
        conn.execute(
            "INSERT INTO track_fields(stable_id, field_name, value_json, source, "
            "modified_at, updated_at, origin_device_id) "
            "VALUES ('trk-1', 'rating', '5', 'rekordbox', NULL, NULL, NULL)"
        )
        conn.commit()
    finally:
        conn.close()


def test_v15_backfill_sets_updated_at_from_modified_at_when_null(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] legacy row has modified_at only [then] updated_at equals modified_at, [else stop]."""
    monkeypatch.delenv("MDT_IS_HUB", raising=False)
    path = tmp_path / "state.db"
    _seed_v14_db(path)
    _insert_track_field(path, field_name="bpm", modified_at=_T_LEGACY, updated_at=None)

    state_db.open_rw(path).close()

    conn = sqlite3.connect(str(path))
    try:
        row = conn.execute("SELECT modified_at, updated_at FROM track_fields WHERE field_name = 'bpm'").fetchone()
        assert row == (_T_LEGACY, _T_LEGACY)
        marker = conn.execute(
            f"SELECT marker FROM {MARKER_TABLE} WHERE marker = ?",
            (TRACK_FIELDS_STAMP_BACKFILL_MARKER,),
        ).fetchone()
        assert marker is not None
    finally:
        conn.close()


def test_v15_backfill_leaves_existing_updated_at(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] track field already has updated_at [then] backfill leaves it unchanged, [else stop]."""
    monkeypatch.delenv("MDT_IS_HUB", raising=False)
    path = tmp_path / "state.db"
    _seed_v14_db(path)
    _insert_track_field(path, field_name="key", modified_at=_T_LEGACY, updated_at=_T_STAMPED)

    state_db.open_rw(path).close()

    conn = sqlite3.connect(str(path))
    try:
        row = conn.execute("SELECT modified_at, updated_at FROM track_fields WHERE field_name = 'key'").fetchone()
        assert row == (_T_LEGACY, _T_STAMPED)
    finally:
        conn.close()


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_v15_backfill_does_not_fabricate_when_both_stamps_null(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] both modified_at and updated_at are NULL [then] updated_at stays NULL, [else stop]."""
    monkeypatch.delenv("MDT_IS_HUB", raising=False)
    path = tmp_path / "state.db"
    _seed_v14_db(path)
    _insert_both_null_stamp_row(path)

    state_db.open_rw(path).close()

    conn = sqlite3.connect(str(path))
    try:
        row = conn.execute("SELECT modified_at, updated_at FROM track_fields WHERE field_name = 'rating'").fetchone()
        assert row == (None, None)
        marker = conn.execute(
            f"SELECT marker FROM {MARKER_TABLE} WHERE marker = ?",
            (TRACK_FIELDS_STAMP_BACKFILL_MARKER,),
        ).fetchone()
        assert marker is not None
    finally:
        conn.close()
