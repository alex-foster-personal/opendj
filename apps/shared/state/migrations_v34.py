"""Migration 33 -> 34: allow 'virtualdj' as a track_fields source (issue #15951, DJIMPORT-10056b).

SQLite cannot ALTER a CHECK, so ``track_fields`` is rebuilt with ``'virtualdj'``
appended to its source list, the same pattern as the v2 -> v3 ``'webui'`` step.
Every row and column is copied. The two views that read ``track_fields`` are
dropped before the rename and recreated from the same SQL their own rungs use,
and the three write-token triggers (dropped with the old table) are recreated
byte-identical to ``migrations_v21.trigger_sql``, which the sync layer compares.
"""

from __future__ import annotations

from .migrations_v6_v8 import TRACK_FIELDS_AVAILABLE_VIEW_SQL
from .migrations_v21 import WRITE_EVENTS, trigger_sql
from .migrations_v33 import TRACK_EFFECTIVE_VIEW_SQL

TRACK_FIELDS_SOURCES: tuple[str, ...] = (
    "mik",
    "rekordbox",
    "djay",
    "serato",
    "traktor",
    "open-dj-tool",
    "manual",
    "inferred",
    "webui",
    "virtualdj",
)
"""The ``track_fields.source`` CHECK list, in order. Mirrors ``types.SOURCES`` (by test)."""

_SOURCE_LIST = ",".join(f"'{source}'" for source in TRACK_FIELDS_SOURCES)

_COLUMNS = (
    "stable_id, field_name, value_json, source, confidence, modified_at, updated_at, origin_device_id, deleted_at"
)

_V34: list[str] = [
    "DROP VIEW IF EXISTS track_effective",
    "DROP VIEW IF EXISTS track_fields_available",
    f"""
    CREATE TABLE track_fields_v34 (
        stable_id    TEXT NOT NULL REFERENCES tracks(stable_id) ON DELETE CASCADE,
        field_name   TEXT NOT NULL,
        value_json   TEXT NOT NULL,
        source       TEXT NOT NULL CHECK (source IN ({_SOURCE_LIST})),
        confidence   REAL CHECK (confidence IS NULL OR
                                 (confidence >= 0 AND confidence <= 1)),
        modified_at  TEXT NOT NULL,
        updated_at   TEXT,
        origin_device_id TEXT,
        deleted_at   TEXT,
        PRIMARY KEY (stable_id, field_name)
    )
    """,
    f"INSERT INTO track_fields_v34({_COLUMNS}) SELECT {_COLUMNS} FROM track_fields",
    "DROP TABLE track_fields",
    "ALTER TABLE track_fields_v34 RENAME TO track_fields",
    *(trigger_sql("track_fields", event) for event in WRITE_EVENTS),
    TRACK_FIELDS_AVAILABLE_VIEW_SQL,
    TRACK_EFFECTIVE_VIEW_SQL,
]

__all__ = ["TRACK_FIELDS_SOURCES", "_V34"]
