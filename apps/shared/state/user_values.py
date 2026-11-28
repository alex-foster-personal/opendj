"""Your own values for track fields (issue #7880).

A user value lives in ``track_user_value`` beside the imported and analysed
data and never changes it: re-import and re-analysis keep writing ``tracks``
and ``track_fields`` only, and every reader goes through the
``track_effective`` view, which serves the user value first. Reverting
tombstones the row, so the stored value shows again and the revert syncs last
writer wins like the set did. Each set and revert is journaled through
:mod:`apps.shared.state.library_org`, so the value it replaced is kept in
``undo_journal``.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Callable, Sequence
from typing import Any

from . import library_org as org
from .key_edit import CAMELOT
from .migrations_v33 import USER_VALUE_FIELDS
from .writer import StateWriter

TABLE: str = "track_user_value"
VIEW: str = "track_effective"

#: A user field's name in ``track_fields`` and ``track_effective``. Only
#: ``comment`` differs: the stored comment field is ``comments``.
STORED_FIELD_NAME: dict[str, str] = {name: ("comments" if name == "comment" else name) for name in USER_VALUE_FIELDS}

_TEXT_FIELDS: frozenset[str] = frozenset({"title", "genre", "comment", "composer", "label"})
_BPM_MAX: float = 1000.0
_YEAR_RANGE: tuple[int, int] = (1000, 9999)
_ENERGY_RANGE: tuple[int, int] = (1, 10)


# ----- validation -------------------------------------------------------------


def _refuse(field: str, why: str) -> org.OrgError:
    return org.OrgError("VALIDATION", f"{field}: {why}", {"field": field})


def _text(field: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _refuse(field, "must be non-empty text")
    return value.strip()


def _int_in(field: str, value: object, bounds: tuple[int, int]) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not bounds[0] <= value <= bounds[1]:
        raise _refuse(field, f"must be a whole number from {bounds[0]} to {bounds[1]}")
    return value


def _artists(field: str, value: object) -> list[str]:
    names = [value] if isinstance(value, str) else value
    if not isinstance(names, list) or not names:
        raise _refuse(field, "must be text or a non-empty list of text")
    return [_text(field, name) for name in names]


def _camelot(field: str, value: object) -> str:
    if not isinstance(value, str) or not CAMELOT.fullmatch(value.strip()):
        raise _refuse(field, "must be a Camelot key such as 8A")
    return value.strip()


def _bpm(field: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _refuse(field, "must be a number")
    bpm = float(value)
    if not math.isfinite(bpm) or not 0 < bpm < _BPM_MAX:
        raise _refuse(field, f"must be above 0 and below {_BPM_MAX:g}")
    return bpm


_CHECKS: dict[str, Callable[[str, object], object]] = {
    **dict.fromkeys(_TEXT_FIELDS, _text),
    "artist": _artists,
    "key": _camelot,
    "bpm": _bpm,
    "year": lambda field, value: _int_in(field, value, _YEAR_RANGE),
    "energy": lambda field, value: _int_in(field, value, _ENERGY_RANGE),
}


def validate_user_value(field: str, value: object) -> str:
    """The canonical ``value_json`` for one user value, or a VALIDATION OrgError."""
    if field not in USER_VALUE_FIELDS:
        raise _refuse(field, f"is not a field you can set; choose one of {list(USER_VALUE_FIELDS)}")
    return json.dumps(_CHECKS[field](field, value), separators=(",", ":"))


# ----- writes -----------------------------------------------------------------


def _require_track(conn: sqlite3.Connection, track_id: str) -> None:
    row = conn.execute("SELECT 1 FROM tracks WHERE stable_id = ? AND deleted_at IS NULL", (track_id,)).fetchone()
    if row is None:
        raise org.OrgError("NOT_FOUND", f"track {track_id!r} does not exist")


def set_user_value(
    writer: StateWriter,
    session_id: str,
    *,
    track_id: str,
    field: str,
    value: object,
    set_by: str,
) -> org.WriteResult:
    """Keep the user's own value for one field. Never writes ``tracks`` or ``track_fields``."""
    value_json = validate_user_value(field, value)
    with org._operation(writer, session_id, "user_value.set") as unit:
        _require_track(writer._conn, track_id)
        row = unit.put(
            TABLE,
            {"track_id": track_id, "field": field},
            {"value_json": value_json, "set_at": unit.now, "set_by": set_by},
        )
        _record_change(writer, track_id, field, reverted=False)
    return org.WriteResult(_display(row), unit.undo_id)


def revert_user_value(writer: StateWriter, session_id: str, *, track_id: str, field: str) -> str | None:
    """Drop the user's value, so the analysed or imported value shows again."""
    if field not in USER_VALUE_FIELDS:
        raise _refuse(field, f"is not a field you can set; choose one of {list(USER_VALUE_FIELDS)}")
    with org._operation(writer, session_id, "user_value.revert") as unit:
        org._live(writer._conn, TABLE, {"track_id": track_id, "field": field})
        unit.tombstone(TABLE, {"track_id": track_id, "field": field})
        _record_change(writer, track_id, field, reverted=True)
    return unit.undo_id


def _record_change(writer: StateWriter, track_id: str, field: str, *, reverted: bool) -> None:
    name = STORED_FIELD_NAME[field]
    writer.record_event(
        kind="track.user_value.revert" if reverted else "track.user_value.set",
        stable_id=track_id,
        payload={"field": name, "changed_fields": [name]},
    )


# ----- reads ------------------------------------------------------------------


def _display(row: dict[str, Any]) -> dict[str, Any]:
    return {**row, "value": json.loads(str(row["value_json"]))}


def _stored_value(conn: sqlite3.Connection, track_id: str, field: str) -> Any:
    """The imported value under the user's own, else None.

    For bpm and key a lane on own analysis serves that instead after a revert;
    the choice belongs to ``apps.analysis.selection``, which this package cannot import.
    """
    if field == "title":
        row = conn.execute("SELECT title FROM tracks WHERE stable_id = ?", (track_id,)).fetchone()
        return None if row is None else row[0]
    if field == "artist":
        row = conn.execute("SELECT artists_json FROM tracks WHERE stable_id = ?", (track_id,)).fetchone()
        return None if row is None or row[0] is None else json.loads(row[0])
    row = conn.execute(
        "SELECT value_json FROM track_fields WHERE stable_id = ? AND field_name = ? AND deleted_at IS NULL",
        (track_id, STORED_FIELD_NAME[field]),
    ).fetchone()
    return None if row is None else json.loads(row[0])


def list_user_values(conn: sqlite3.Connection, track_id: str | None = None) -> list[dict[str, Any]]:
    """Live user values, each with ``value`` and the imported ``stored_value`` under it."""
    where = {} if track_id is None else {"track_id": track_id}
    rows = sorted(org.list_rows(conn, TABLE, where), key=lambda row: (row["track_id"], row["field"]))
    return [{**_display(row), "stored_value": _stored_value(conn, row["track_id"], row["field"])} for row in rows]


def user_values_for(conn: sqlite3.Connection, stable_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    """``{stable_id: {stored field name: value}}`` of live user values, for a Python overlay."""
    out: dict[str, dict[str, Any]] = {}
    if (
        not stable_ids
        or conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'view' AND name = ?", (VIEW,)).fetchone() is None
    ):
        return out
    chunk = 500
    for start in range(0, len(stable_ids), chunk):
        sub = list(stable_ids[start : start + chunk])
        marks = ",".join("?" * len(sub))
        for stable_id, field_name, value_json in conn.execute(
            f"SELECT stable_id, field_name, value_json FROM {VIEW} WHERE origin = 'user' AND stable_id IN ({marks})",
            sub,
        ):
            out.setdefault(stable_id, {})[field_name] = json.loads(value_json)
    return out


def effective_identity_sql(field: str, table: str = "tracks") -> str:
    """An effective title, or JSON artist list, for an internal SQL table alias.

    The same answer as ``track_effective``, read by primary key: a correlated
    subquery on that compound view makes SQLite build the whole view first.
    """
    column = {"title": "title", "artist": "artists_json"}.get(field)
    if column is None:
        raise ValueError(f"{field!r} is not a track identity field")
    value = "ei.value_json" if field == "artist" else "json_extract(ei.value_json, '$')"
    return (
        f"COALESCE((SELECT {value} FROM {TABLE} ei WHERE ei.track_id = {table}.stable_id "
        f"AND ei.field = '{field}' AND ei.deleted_at IS NULL), {table}.{column})"
    )


def user_value_sql(field_name: str, table: str = "tracks") -> str:
    """A scalar subquery for the user value of one stored field on ``{table}.stable_id``.

    For SQL that also has an analysed branch: ``COALESCE(user_value_sql(...), analysed)``.
    """
    if field_name not in STORED_FIELD_NAME.values():
        raise ValueError(f"{field_name!r} has no user value")
    return (
        f"(SELECT json_extract(ue.value_json, '$') FROM {VIEW} ue "
        f"WHERE ue.stable_id = {table}.stable_id AND ue.field_name = '{field_name}' "
        "AND ue.origin = 'user')"
    )


__all__ = [
    "STORED_FIELD_NAME",
    "USER_VALUE_FIELDS",
    "effective_identity_sql",
    "list_user_values",
    "revert_user_value",
    "set_user_value",
    "user_value_sql",
    "user_values_for",
    "validate_user_value",
]
