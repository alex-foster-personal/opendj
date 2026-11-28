"""Open DJ's own play log: one ``events`` row per track played in Open DJ.

PLAYS-01. The library's play count used to be rekordbox ``DJPlayCount`` alone,
so a track played only in Open DJ read 0 forever. Open DJ already measures
what the room heard (``apps/webui/frontend/src/lib/sets/deck-audibility.ts``),
but the set recorder only banks it while REC is running. This log is the
always-on half: the browser posts one play per deck load once that load has
been audible for :data:`PLAY_THRESHOLD_S`, and the library adds these to the
imported count.

Storage is the state layer's ``events`` table, ``kind = 'track_played'``. Each
play is one row (insert only, never updated in place); a delete removes the
whole row so counts stay re-derivable. The table is
``machine_local`` in the CloudSync register, so each machine counts its own
plays until the event log syncs (a known limit, recorded in PLAYS-01).

``play_id`` makes a post idempotent: the browser retries a failed post, and a
retry that did land the first time must not count twice.

Imported plays (DJIMPORT-10066 Serato sessions, DJIMPORT-10069 Traktor
history): another app's history lands in the same table through
:func:`import_plays`, each row labeled with a ``source`` key and stamped with
the play's original time. They skip the audibility threshold: that app's own
"played" verdict is the one being imported. Rows the browser writes carry no
``source`` and read as :data:`OPENDJ_SOURCE`.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from apps.shared.state.sync_stamp import canonical_from, parse_canonical

PLAY_KIND = "track_played"
OPENDJ_SOURCE = "opendj"

#: Audible seconds after which a deck load counts as a play. Same default as
#: the set analytics read filter (``apps.play_analytics.query
#: .DEFAULT_MIN_AUDIBLE_S``) and private-path-redacted,
#: so "played" means one thing across sets and the library. The browser
#: applies it before posting; the server refuses a post below it.
PLAY_THRESHOLD_S = 60.0

#: Local hour at which one history day rolls over to the next. A set running past
#: midnight stays one day (rekordbox splits by session; Open DJ by night).
HISTORY_DAY_ROLLOVER_HOUR = 6

_SQL_CHUNK = 500


@dataclass(frozen=True)
class DeletedPlays:
    """Result of deleting plays in a time window."""

    count: int
    stable_ids: tuple[str, ...]


@dataclass(frozen=True)
class OwnPlays:
    """Open DJ plays of one track."""

    count: int
    last_played_at: str | None


@dataclass(frozen=True)
class ImportedPlay:
    """One play another app logged, with its original time and a stable id."""

    stable_id: str
    play_id: str
    ts: str
    audible_s: float | None = None
    deck: int | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    #: Per-play source label; :func:`import_plays` uses it when no ``source`` is passed.
    source: str | None = field(default=None, kw_only=True)
    #: The file the play was read from (Traktor history).
    origin: str | None = field(default=None, kw_only=True)
    #: Seconds the source app says the track played, when ``audible_s`` is unset.
    played_s: float | None = field(default=None, kw_only=True)


def _chunked(seq: Sequence[str]) -> Iterator[Sequence[str]]:
    for i in range(0, len(seq), _SQL_CHUNK):
        yield seq[i : i + _SQL_CHUNK]


def play_recorded(conn: sqlite3.Connection, stable_id: str, play_id: str) -> bool:
    """Whether this ``play_id`` is already logged for this track."""
    row = conn.execute(
        "SELECT 1 FROM events WHERE stable_id = ? AND kind = ? "
        "AND json_extract(payload_json, '$.play_id') = ? LIMIT 1",
        (stable_id, PLAY_KIND, play_id),
    ).fetchone()
    return row is not None


def play_payload(
    *,
    play_id: str,
    audible_s: float,
    deck: int | None,
    duration_ms: int | None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """The ``events.payload_json`` body of one play row.

    ``session_id`` links the play to the set recording running when it was
    played (#10389); the key is stored only when one is given.
    """
    if audible_s < PLAY_THRESHOLD_S:
        raise ValueError(
            f"audible_s {audible_s} is below the {PLAY_THRESHOLD_S} s play threshold"
        )
    payload: dict[str, Any] = {
        "play_id": play_id,
        "audible_s": round(float(audible_s), 3),
        "deck": deck,
        "duration_ms": duration_ms,
        "threshold_s": PLAY_THRESHOLD_S,
    }
    if session_id is not None:
        payload["session_id"] = session_id
    return payload


def imported_play_ids(conn: sqlite3.Connection, source: str) -> set[str]:
    """``play_id``s already logged from ``source``, across every track."""
    rows = conn.execute(
        "SELECT json_extract(payload_json, '$.play_id') FROM events "
        "WHERE kind = ? AND json_extract(payload_json, '$.source') = ?",
        (PLAY_KIND, source),
    )
    return {str(play_id) for (play_id,) in rows}


def bulk_own_plays(conn: sqlite3.Connection, stable_ids: Sequence[str]) -> dict[str, OwnPlays]:
    """Play count and latest play per track, every play the log holds (Open DJ's
    own and imported ones); tracks with none are absent."""
    ids = list(dict.fromkeys(stable_ids))
    out: dict[str, OwnPlays] = {}
    for chunk in _chunked(ids):
        placeholders = ",".join("?" * len(chunk))
        for sid, count, last in conn.execute(
            "SELECT stable_id, COUNT(*), MAX(ts) FROM events "
            f"WHERE kind = ? AND stable_id IN ({placeholders}) GROUP BY stable_id",
            (PLAY_KIND, *chunk),
        ):
            out[str(sid)] = OwnPlays(count=int(count), last_played_at=last)
    return out


def record_play(  # noqa: PLR0913 (keyword-only play fields)
    conn: sqlite3.Connection,
    stable_id: str,
    *,
    play_id: str,
    audible_s: float,
    deck: int | None,
    duration_ms: int | None,
    ts: str,
    actor: str,
    session_id: str | None = None,
) -> bool:
    """Log one play; False when this ``play_id`` was already logged.

    The caller owns the transaction (``BEGIN IMMEDIATE`` so the duplicate
    check and the insert cannot interleave with a concurrent retry).
    """
    payload = play_payload(
        play_id=play_id,
        audible_s=audible_s,
        deck=deck,
        duration_ms=duration_ms,
        session_id=session_id,
    )
    if play_recorded(conn, stable_id, play_id):
        return False
    conn.execute(
        "INSERT INTO events(ts, kind, stable_id, payload_json, actor) VALUES (?, ?, ?, ?, ?)",
        (
            ts,
            PLAY_KIND,
            stable_id,
            json.dumps(payload, sort_keys=True, separators=(",", ":")),
            actor,
        ),
    )
    return True


def _rollover_local(day: date, tz: tzinfo | None) -> datetime:
    """The rollover hour on ``day`` as an aware datetime (machine local zone when ``tz`` is None)."""
    wall = datetime(day.year, day.month, day.day, HISTORY_DAY_ROLLOVER_HOUR, tzinfo=tz)
    return wall.astimezone() if tz is None else wall


def history_day_bounds(day: date, tz: tzinfo | None = None) -> tuple[str, str]:
    """Canonical UTC ``[start, end)`` for one history day: the rollover on ``day`` to the next one.

    ``tz=None`` uses the machine local zone; each bound is its own wall-time ``astimezone()``
    so a DST fall-back night yields a 25-hour window instead of pinning the start offset.
    """
    start = _rollover_local(day, tz)
    end = _rollover_local(day + timedelta(days=1), tz)
    return canonical_from(start), canonical_from(end)


def night_of(now: datetime, tz: tzinfo | None = None) -> date:
    """The history day ``now`` belongs to: today from the rollover on, yesterday before it."""
    if now.tzinfo is None:
        raise ValueError("night_of needs a timezone-aware datetime")
    local = now.astimezone(tz) if tz is not None else now.astimezone()
    if local.hour >= HISTORY_DAY_ROLLOVER_HOUR:
        return local.date()
    return local.date() - timedelta(days=1)


def night_start(now: datetime, tz: tzinfo | None = None) -> str:
    """Canonical UTC start of tonight: the most recent local rollover at or before ``now``."""
    return history_day_bounds(night_of(now, tz), tz)[0]


@dataclass(frozen=True)
class PlayRow:
    """One logged play, as read back for a tracklist."""

    stable_id: str
    play_id: str | None
    played_at: str
    deck: int | None
    source: str
    #: The set recording the play belongs to, when the page sent one (#10389).
    session_id: str | None = None


_PLAY_ROW_COLUMNS = (
    "SELECT ts, stable_id, json_extract(payload_json, '$.play_id'), "
    "json_extract(payload_json, '$.deck'), "
    "COALESCE(json_extract(payload_json, '$.source'), ?), "
    "json_extract(payload_json, '$.session_id') "
)


def _play_row(ts: Any, sid: Any, pid: Any, deck: Any, source: Any, session_id: Any) -> PlayRow:
    return PlayRow(
        stable_id=str(sid),
        play_id=None if pid is None else str(pid),
        played_at=str(ts),
        deck=None if deck is None else int(deck),
        source=str(source),
        session_id=None if session_id is None else str(session_id),
    )


def plays_of(conn: sqlite3.Connection, stable_id: str) -> list[PlayRow]:
    """Every logged play of one track, oldest first (ties in insert order)."""
    return [
        _play_row(*row)
        for row in conn.execute(
            _PLAY_ROW_COLUMNS + "FROM events WHERE kind = ? AND stable_id = ? ORDER BY ts, rowid",
            (OPENDJ_SOURCE, PLAY_KIND, stable_id),
        )
    ]


def plays_since(
    conn: sqlite3.Connection, since_ts: str, until_ts: str | None = None
) -> list[PlayRow]:
    """Every play with ``since_ts <= ts`` (and ``ts < until_ts`` when given), oldest first (ties in insert order)."""
    until_sql, until_args = ("", ()) if until_ts is None else (" AND ts < ?", (until_ts,))
    return [
        _play_row(*row)
        for row in conn.execute(
            _PLAY_ROW_COLUMNS + f"FROM events WHERE kind = ? AND ts >= ?{until_sql} ORDER BY ts, rowid",
            (OPENDJ_SOURCE, PLAY_KIND, since_ts, *until_args),
        )
    ]


def history_days(conn: sqlite3.Connection, tz: tzinfo | None = None) -> list[tuple[date, int]]:
    """Play count per history day (rollover-hour boundaries in ``tz``), newest day first."""
    counts: dict[date, int] = {}
    for (ts,) in conn.execute("SELECT ts FROM events WHERE kind = ?", (PLAY_KIND,)):
        day = night_of(parse_canonical(str(ts)), tz)
        counts[day] = counts.get(day, 0) + 1
    return sorted(counts.items(), reverse=True)


def delete_play(conn: sqlite3.Connection, stable_id: str, play_id: str) -> bool:
    """Remove one logged play; ``False`` when this track has no play with this id."""
    cur = conn.execute(
        "DELETE FROM events WHERE kind = ? AND stable_id = ? "
        "AND json_extract(payload_json, '$.play_id') = ?",
        (PLAY_KIND, stable_id, play_id),
    )
    return cur.rowcount > 0


def delete_plays_between(conn: sqlite3.Connection, start_ts: str, end_ts: str) -> DeletedPlays:
    """Remove every play with ``start_ts <= ts < end_ts``; return count and touched stable_ids."""
    stable_ids = [
        str(row[0])
        for row in conn.execute(
            "SELECT DISTINCT stable_id FROM events WHERE kind = ? AND ts >= ? AND ts < ? ORDER BY stable_id",
            (PLAY_KIND, start_ts, end_ts),
        )
    ]
    cur = conn.execute(
        "DELETE FROM events WHERE kind = ? AND ts >= ? AND ts < ?",
        (PLAY_KIND, start_ts, end_ts),
    )
    return DeletedPlays(count=cur.rowcount, stable_ids=tuple(stable_ids))


def plays_by_source(conn: sqlite3.Connection, stable_id: str) -> dict[str, OwnPlays]:
    """Plays of one track keyed by source; rows with no ``source`` are Open DJ's."""
    return {
        str(source): OwnPlays(count=int(count), last_played_at=last)
        for source, count, last in conn.execute(
            "SELECT COALESCE(json_extract(payload_json, '$.source'), ?), COUNT(*), MAX(ts) "
            "FROM events WHERE kind = ? AND stable_id = ? GROUP BY 1",
            (OPENDJ_SOURCE, PLAY_KIND, stable_id),
        )
    }


def import_plays(
    conn: sqlite3.Connection,
    plays: Sequence[ImportedPlay],
    *,
    actor: str,
    source: str | None = None,
) -> int:
    """Log plays from another app; returns rows written, skipping logged ``play_id`` s.

    ``source`` labels every play; when omitted each play's own ``source`` does.
    A ``play_id`` already logged for the track, or from the same source on any
    track, is skipped. The 60 s threshold is not re-applied: the source app's
    own "played" verdict is the record, and ``threshold_s: null`` in the row
    says so. The caller owns the transaction, as for :func:`record_play`.
    """
    if source == OPENDJ_SOURCE:
        raise ValueError("imported plays cannot carry Open DJ's own source label")
    seen: dict[str, set[str]] = {}
    written = 0
    for play in plays:
        label = source if source is not None else play.source
        if label is None:
            raise ValueError(f"imported play {play.play_id!r} has no source label")
        if label == OPENDJ_SOURCE:
            raise ValueError("imported plays cannot carry Open DJ's own source label")
        ids = seen.setdefault(label, imported_play_ids(conn, label))
        if play.play_id in ids or play_recorded(conn, play.stable_id, play.play_id):
            continue
        audible = play.audible_s if play.audible_s is not None else play.played_s
        payload = {
            **play.detail,
            **({} if play.origin is None else {"origin": play.origin}),
            "play_id": play.play_id,
            "source": label,
            "audible_s": None if audible is None else round(float(audible), 3),
            "deck": play.deck,
            "duration_ms": None,
            "threshold_s": None,
        }
        conn.execute(
            "INSERT INTO events(ts, kind, stable_id, payload_json, actor) VALUES (?, ?, ?, ?, ?)",
            (play.ts, PLAY_KIND, play.stable_id,
             json.dumps(payload, sort_keys=True, separators=(",", ":")), actor),
        )
        ids.add(play.play_id)
        written += 1
    return written


__all__ = [
    "HISTORY_DAY_ROLLOVER_HOUR",
    "OPENDJ_SOURCE",
    "PLAY_KIND",
    "PLAY_THRESHOLD_S",
    "DeletedPlays",
    "ImportedPlay",
    "OwnPlays",
    "PlayRow",
    "bulk_own_plays",
    "delete_play",
    "delete_plays_between",
    "history_day_bounds",
    "history_days",
    "import_plays",
    "imported_play_ids",
    "night_of",
    "night_start",
    "play_payload",
    "play_recorded",
    "plays_by_source",
    "plays_since",
    "record_play",
]
