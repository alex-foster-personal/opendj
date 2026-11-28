"""Migration 32 -> 33: your own values for track fields (issue #7880).

``track_user_value`` keeps one user value per ``(track_id, field)`` beside the
imported and analysed data, which it never changes. ``track_effective`` is the
one read surface: a drop-in, long-form superset of live ``track_fields`` where
a live user value replaces the imported row for the same field, and ``title`` /
``artist`` come from ``tracks``. Own analysis is NOT in the view: which analysis
a lane serves is the user's source selection (``apps.analysis.selection``), and a
view that preferred own analysis would override a selected rekordbox source. Reverting tombstones the user row
(``deleted_at``), so the revert syncs last writer wins like every other row.
"""

from __future__ import annotations

from .migrations_v21 import WRITE_TOKEN_TABLE, trigger_name, trigger_sql
from .migrations_v30 import EXPECTED_TRIGGERS as _V30_TRIGGERS

USER_VALUE_FIELDS: tuple[str, ...] = (
    "title",
    "artist",
    "key",
    "bpm",
    "genre",
    "comment",
    "composer",
    "label",
    "year",
    "energy",
)
"""Fields a user may keep their own value for. Mirrored by the table CHECK."""

V33_WRITE_TOKEN_TABLES: tuple[str, ...] = ("track_user_value",)

_V33_TRIGGERS: dict[str, str] = {
    trigger_name(table, event): trigger_sql(table, event)
    for table in V33_WRITE_TOKEN_TABLES
    for event in ("INSERT", "UPDATE", "DELETE")
}

EXPECTED_TRIGGERS: dict[str, str] = {**_V30_TRIGGERS, **_V33_TRIGGERS}

_FIELD_LIST = ", ".join(f"'{name}'" for name in USER_VALUE_FIELDS)

#: The stored ``track_fields`` name of a user field: only ``comment`` differs.
_STORED_NAME_SQL = "CASE u.field WHEN 'comment' THEN 'comments' ELSE u.field END"

TRACK_EFFECTIVE_VIEW_SQL = f"""
    CREATE VIEW track_effective AS
    SELECT u.track_id AS stable_id,
           {_STORED_NAME_SQL} AS field_name,
           u.value_json AS value_json,
           'user' AS source,
           1.0 AS confidence,
           u.updated_at AS modified_at,
           u.updated_at AS updated_at,
           u.origin_device_id AS origin_device_id,
           NULL AS deleted_at,
           'user' AS origin
    FROM track_user_value u
    WHERE u.deleted_at IS NULL
    UNION ALL
    SELECT f.stable_id, f.field_name, f.value_json, f.source, f.confidence,
           f.modified_at, f.updated_at, f.origin_device_id, f.deleted_at,
           'stored' AS origin
    FROM track_fields f
    WHERE f.deleted_at IS NULL
      AND NOT EXISTS (
          SELECT 1 FROM track_user_value u
          WHERE u.track_id = f.stable_id AND u.deleted_at IS NULL
            AND {_STORED_NAME_SQL} = f.field_name
      )
    UNION ALL
    SELECT t.stable_id, 'title', json_quote(t.title), 'tracks', 1.0,
           t.updated_at, t.updated_at, t.origin_device_id, NULL, 'stored'
    FROM tracks t
    WHERE t.title IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM track_user_value u
          WHERE u.track_id = t.stable_id AND u.field = 'title' AND u.deleted_at IS NULL
      )
    UNION ALL
    SELECT t.stable_id, 'artist', t.artists_json, 'tracks', 1.0,
           t.updated_at, t.updated_at, t.origin_device_id, NULL, 'stored'
    FROM tracks t
    WHERE t.artists_json IS NOT NULL AND json_valid(t.artists_json)
      AND NOT EXISTS (
          SELECT 1 FROM track_user_value u
          WHERE u.track_id = t.stable_id AND u.field = 'artist' AND u.deleted_at IS NULL
      )
    """
"""The one read surface over user values, ``track_fields`` and ``tracks``. Rebuilt verbatim by v34."""

_V33: list[str] = [
    f"""
    CREATE TABLE track_user_value (
        track_id TEXT NOT NULL REFERENCES tracks(stable_id),
        field TEXT NOT NULL CHECK (field IN ({_FIELD_LIST})),
        value_json TEXT NOT NULL CHECK (json_valid(value_json)),
        set_at TEXT NOT NULL,
        set_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        origin_device_id TEXT,
        deleted_at TEXT,
        PRIMARY KEY (track_id, field)
    )
    """,
    "CREATE INDEX idx_track_user_value_live ON track_user_value(track_id) WHERE deleted_at IS NULL",
    TRACK_EFFECTIVE_VIEW_SQL,
    *(
        f"INSERT INTO {WRITE_TOKEN_TABLE}(table_name, token) VALUES ('{table}', randomblob(16))"
        for table in V33_WRITE_TOKEN_TABLES
    ),
    *_V33_TRIGGERS.values(),
]

__all__ = [
    "EXPECTED_TRIGGERS",
    "TRACK_EFFECTIVE_VIEW_SQL",
    "USER_VALUE_FIELDS",
    "V33_WRITE_TOKEN_TABLES",
    "_V33",
]
