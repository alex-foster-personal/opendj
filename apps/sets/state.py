"""Per-set SQLite shim (session + event timeline).

Plan 12-01 Step 1. By default this shim lives in its own file
(``private-path-redacted``) so Phase 12 can ship without a hard dep on
Phase 5's ``apps.shared.state``. Event shape is per CONTEXT D3:

    {session_id, timestamp_s, wall_clock, deck, track_stable_id,
     action, value, source}

A ``backend=`` parameter (Option A from the Phase 5 wire-up brief)
now lets a caller pass in a custom ``Callable[[], sqlite3.Connection]``
(for example :func:`apps.shared.state.db.open_rw`), so the sets tables
can be layered on top of the same ``state.db`` the rest of Phase 5
uses. When the Phase 5 backend is in play, the per-set timeline table
is created as ``set_events`` (instead of ``events``) to avoid
colliding with Phase 5's own ``events`` table, and all reads/writes
are routed through that aliased name.

NOTE(phase-5-full-migration): Option B would migrate the session + event
timeline into Phase 5's shared schema (events via kind='set_event' on
the main events table, sets via a new Phase 5 migration). That is the
longer-term target; this Option A keeps Phase 12 shippable today while
unlocking the shared-DB path for tests and tools that want a single
sqlite file.

Every write goes through :class:`SetsState`. Tests use the
``SETS_DB`` path override or the ``backend=`` hook for hermetic runs.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import paths as sets_paths
from .control_events import ControlEventV2
from .manifest import now_iso

# ---------------------------------------------------------------------------
# schema
# ---------------------------------------------------------------------------

SCHEMA_SQL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS sets (
        session_id     TEXT PRIMARY KEY,
        started_at     TEXT NOT NULL,
        ended_at       TEXT,
        capture_device TEXT NOT NULL,
        share_state    TEXT NOT NULL DEFAULT 'private'
                          CHECK (share_state IN ('private','shared_local','shared_cloud')),
        notes          TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS events (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id      TEXT NOT NULL REFERENCES sets(session_id) ON DELETE CASCADE,
        timestamp_s     REAL NOT NULL,
        wall_clock      TEXT NOT NULL,
        deck            TEXT,
        track_stable_id TEXT,
        action          TEXT NOT NULL,
        value_json      TEXT,
        source          TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, timestamp_s)",
    """
    CREATE TABLE IF NOT EXISTS control_events (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id      TEXT NOT NULL REFERENCES sets(session_id) ON DELETE CASCADE,
        seq             INTEGER NOT NULL,
        sample          INTEGER NOT NULL,
        sample_rate     INTEGER NOT NULL,
        wall_clock      TEXT NOT NULL,
        control         TEXT NOT NULL,
        value_json      TEXT NOT NULL,
        kind            TEXT NOT NULL CHECK (kind IN ('set', 'trigger')),
        source          TEXT NOT NULL,
        deck            INTEGER,
        UNIQUE(session_id, seq)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_control_events_session ON control_events(session_id, seq)",
)


# Alternative schema for the Phase 5-backend path. Renames ``events``
# to ``set_events`` so we do not collide with the canonical Phase 5
# events table (which has a completely different shape: ts/kind/
# stable_id/payload_json/actor). ``sets`` stays the same.
_PHASE5_SCHEMA_SQL: tuple[str, ...] = (
    SCHEMA_SQL[0],
    """
    CREATE TABLE IF NOT EXISTS set_events (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id      TEXT NOT NULL REFERENCES sets(session_id) ON DELETE CASCADE,
        timestamp_s     REAL NOT NULL,
        wall_clock      TEXT NOT NULL,
        deck            TEXT,
        track_stable_id TEXT,
        action          TEXT NOT NULL,
        value_json      TEXT,
        source          TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_set_events_session ON set_events(session_id, timestamp_s)",
    SCHEMA_SQL[3],
    SCHEMA_SQL[4],
)


# Type alias for the backend hook. The callable receives the caller's
# configured db_path and must return an already-open sqlite3.Connection
# with Phase 5 pragmas + migrations applied. :func:`apps.shared.state.
# db.open_rw` matches this signature exactly.
Backend = Callable[[Path], sqlite3.Connection]


# ---------------------------------------------------------------------------
# domain types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SessionRow:
    """Row from the ``sets`` table."""

    session_id: str
    started_at: str
    ended_at: str | None
    capture_device: str
    share_state: str
    notes: str | None


@dataclass(frozen=True)
class Event:
    """One timeline event (mirrored between JSONL + events table)."""

    session_id: str
    timestamp_s: float
    wall_clock: str
    action: str
    source: str
    deck: str | None = None
    track_stable_id: str | None = None
    value: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialise as the JSONL canonical shape."""
        return asdict(self)


# ---------------------------------------------------------------------------
# state helper
# ---------------------------------------------------------------------------


def _ensure_schema(conn: sqlite3.Connection, *, events_table: str = "events") -> None:
    schema = _PHASE5_SCHEMA_SQL if events_table == "set_events" else SCHEMA_SQL
    for stmt in schema:
        conn.execute(stmt)


def _value_json(value: dict[str, Any]) -> str | None:
    """Compact JSON for the ``value_json`` column; empty dict stores NULL."""
    return json.dumps(value, separators=(",", ":")) if value else None


class SetsState:
    """Thread-safe writer over the sets DB.

    Creates its own connection per call; SQLite handles cross-thread
    work via ``check_same_thread=False`` and a lock. This mirrors the
    pattern from :mod:`apps.shared.state.db` but with a lighter
    surface.

    Pass ``backend=apps.shared.state.db.open_rw`` (or any other
    ``Callable[[Path], sqlite3.Connection]``) to route connections
    through Phase 5's open_rw helper. In that mode the timeline table
    is called ``set_events`` (not ``events``) so we don't collide with
    Phase 5's canonical events table.
    """

    def __init__(
        self,
        db_path: Path | None = None,
        *,
        backend: Backend | None = None,
    ) -> None:
        self.db_path: Path = Path(db_path) if db_path is not None else sets_paths.SETS_DB
        self._backend = backend
        # Under the Phase 5 backend we rename the timeline table.
        self._events_table: str = "set_events" if backend is not None else "events"
        self._lock = threading.Lock()
        self._ensured = False

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if self._backend is not None:
            # Phase 5 backend owns pragmas + core migrations.
            conn = self._backend(self.db_path)
        else:
            conn = sqlite3.connect(
                str(self.db_path),
                isolation_level=None,
                check_same_thread=False,
            )
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
        if not self._ensured:
            _ensure_schema(conn, events_table=self._events_table)
            self._ensured = True
        return conn

    @contextmanager
    def _rw(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn
            finally:
                conn.close()

    # --- sessions ------------------------------------------------------

    def open_session(
        self,
        session_id: str,
        *,
        capture_device: str,
        started_at: str | None = None,
        notes: str | None = None,
    ) -> SessionRow:
        """Insert a new ``sets`` row; ``share_state`` defaults to ``private``.

        Raises :class:`sqlite3.IntegrityError` if ``session_id`` already
        exists. The caller owns collision handling (see
        ``record.resolve_session_id``).
        """
        started = started_at or now_iso()
        with self._rw() as conn:
            conn.execute(
                """
                INSERT INTO sets(session_id, started_at, capture_device, share_state, notes)
                VALUES (?, ?, ?, 'private', ?)
                """,
                (session_id, started, capture_device, notes),
            )
        return SessionRow(
            session_id=session_id,
            started_at=started,
            ended_at=None,
            capture_device=capture_device,
            share_state="private",
            notes=notes,
        )

    def end_session(self, session_id: str, *, ended_at: str | None = None) -> None:
        """Stamp ``ended_at`` on an existing session."""
        stamp = ended_at or now_iso()
        with self._rw() as conn:
            conn.execute(
                "UPDATE sets SET ended_at = ? WHERE session_id = ?",
                (stamp, session_id),
            )

    def get_session(self, session_id: str) -> SessionRow | None:
        with self._rw() as conn:
            row = conn.execute(
                """
                SELECT session_id, started_at, ended_at, capture_device,
                       share_state, notes
                FROM sets WHERE session_id = ?
                """,
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        return SessionRow(*row)

    def list_sessions(self) -> list[SessionRow]:
        with self._rw() as conn:
            rows = conn.execute(
                """
                SELECT session_id, started_at, ended_at, capture_device,
                       share_state, notes
                FROM sets ORDER BY started_at DESC
                """
            ).fetchall()
        return [SessionRow(*r) for r in rows]

    # --- events --------------------------------------------------------

    def record_event(self, event: Event) -> int:
        """Append a timeline event to the timeline table (``events`` or
        ``set_events`` depending on backend).

        Returns the new row id.
        """
        tbl = self._events_table
        with self._rw() as conn:
            cur = conn.execute(
                f"""
                INSERT INTO {tbl}(session_id, timestamp_s, wall_clock, deck,
                                   track_stable_id, action, value_json, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.session_id,
                    event.timestamp_s,
                    event.wall_clock,
                    event.deck,
                    event.track_stable_id,
                    event.action,
                    _value_json(event.value),
                    event.source,
                ),
            )
            return int(cur.lastrowid or 0)

    def update_event_value(self, event_id: int, value: dict[str, Any]) -> None:
        """Replace one event's ``value_json`` in place.

        Used by the Open DJ deck observer, which writes a play row as soon
        as a track becomes audible and then keeps its accumulated dwell
        current as the track keeps sounding. The row has to exist from the
        first audible second so a crash cannot lose the play, which means
        the dwell it carries has to be refreshable.

        Only the payload moves. The identity of the row -- session, deck,
        track, action, wall clock -- is fixed at insert and never rewritten,
        so this cannot silently repoint a play at another track.
        """
        tbl = self._events_table
        with self._rw() as conn:
            cur = conn.execute(
                f"UPDATE {tbl} SET value_json = ? WHERE id = ?",
                (_value_json(value), event_id),
            )
            if cur.rowcount != 1:
                raise KeyError(f"{tbl} row {event_id} not found; refusing to silently discard a dwell update")

    def fetch_events(
        self,
        session_id: str,
        *,
        since_s: float | None = None,
        action: str | None = None,
    ) -> list[Event]:
        """Return events for ``session_id`` in chronological order."""
        tbl = self._events_table
        sql = [
            f"""
            SELECT session_id, timestamp_s, wall_clock, deck, track_stable_id,
                   action, value_json, source
            FROM {tbl} WHERE session_id = ?
            """
        ]
        args: list[Any] = [session_id]
        if since_s is not None:
            sql.append("AND timestamp_s >= ?")
            args.append(since_s)
        if action is not None:
            sql.append("AND action = ?")
            args.append(action)
        sql.append("ORDER BY timestamp_s ASC, id ASC")
        with self._rw() as conn:
            rows = conn.execute(" ".join(sql), args).fetchall()
        return [_row_to_event(r) for r in rows]

    def count_events(self, session_id: str) -> int:
        tbl = self._events_table
        with self._rw() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) FROM {tbl} WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return int(row[0] if row else 0)

    # --- control events (SETREC-03) ------------------------------------

    def record_control_event(self, event: ControlEventV2 | Mapping[str, Any]) -> int:
        """Append one v2 control row; ``seq`` must be unique per session."""
        if isinstance(event, ControlEventV2):
            session_id = event.session_id
            seq = event.seq
            sample = event.sample
            sample_rate = event.sample_rate
            wall_clock = event.wall_clock
            control = event.control
            value = event.value
            kind = event.kind
            source = event.source
            deck = event.deck
        else:
            session_id = str(event["session_id"])
            seq = int(event["seq"])
            sample = int(event["sample"])
            sample_rate = int(event["sample_rate"])
            wall_clock = str(event["wall_clock"])
            control = str(event["control"])
            value = event["value"]
            kind = str(event["kind"])
            source = str(event["source"])
            deck = event.get("deck")
        with self._rw() as conn:
            cur = conn.execute(
                """
                INSERT INTO control_events(
                    session_id, seq, sample, sample_rate, wall_clock, control,
                    value_json, kind, source, deck
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    seq,
                    sample,
                    sample_rate,
                    wall_clock,
                    control,
                    json.dumps(value, separators=(",", ":"), sort_keys=True),
                    kind,
                    source,
                    deck,
                ),
            )
            return int(cur.lastrowid or 0)

    def max_control_seq(self, session_id: str) -> int | None:
        with self._rw() as conn:
            row = conn.execute(
                "SELECT MAX(seq) FROM control_events WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        if row is None or row[0] is None:
            return None
        return int(row[0])

    def fetch_control_events(self, session_id: str) -> list[dict[str, Any]]:
        return [row.to_dict() for row in self.list_control_events(session_id)]

    def list_control_events(self, session_id: str) -> list[ControlEventV2]:
        from .control_events import parse_control_event_v2

        with self._rw() as conn:
            rows = conn.execute(
                """
                SELECT session_id, seq, sample, sample_rate, wall_clock, control,
                       value_json, kind, source, deck
                FROM control_events
                WHERE session_id = ?
                ORDER BY seq ASC
                """,
                (session_id,),
            ).fetchall()
        out: list[ControlEventV2] = []
        for row in rows:
            value = json.loads(row[6])
            payload = {
                "v": 2,
                "session_id": row[0],
                "seq": row[1],
                "sample": row[2],
                "sample_rate": row[3],
                "wall_clock": row[4],
                "control": row[5],
                "value": value,
                "kind": row[7],
                "source": row[8],
            }
            if row[9] is not None:
                payload["deck"] = int(row[9])
            out.append(parse_control_event_v2(payload))
        return out

    def import_session(
        self,
        session_id: str,
        *,
        started_at: str,
        ended_at: str | None,
        capture_device: str,
        notes: str | None,
        events: list[Event],
    ) -> None:
        """Insert one private session and all its events in a single transaction.

        Raises :class:`sqlite3.IntegrityError` when ``session_id`` already exists.
        Used by portable import so a half-written session never leaves a stray row.
        """
        tbl = self._events_table
        with self._rw() as conn:
            conn.execute("BEGIN")
            try:
                conn.execute(
                    """
                    INSERT INTO sets(session_id, started_at, ended_at, capture_device,
                                     share_state, notes)
                    VALUES (?, ?, ?, ?, 'private', ?)
                    """,
                    (session_id, started_at, ended_at, capture_device, notes),
                )
                conn.executemany(
                    f"""
                    INSERT INTO {tbl}(session_id, timestamp_s, wall_clock, deck,
                                       track_stable_id, action, value_json, source)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            session_id,
                            ev.timestamp_s,
                            ev.wall_clock,
                            ev.deck,
                            ev.track_stable_id,
                            ev.action,
                            _value_json(ev.value),
                            ev.source,
                        )
                        for ev in events
                    ],
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def delete_session(self, session_id: str) -> None:
        """Remove a session row; timeline events cascade via foreign key.

        Used only for portable-import rollback when filesystem writes fail.
        """
        with self._rw() as conn:
            conn.execute("DELETE FROM sets WHERE session_id = ?", (session_id,))


def _row_to_event(row: tuple[Any, ...]) -> Event:
    (session_id, timestamp_s, wall_clock, deck, track_stable_id, action, value_json, source) = row
    return Event(
        session_id=session_id,
        timestamp_s=float(timestamp_s),
        wall_clock=wall_clock,
        deck=deck,
        track_stable_id=track_stable_id,
        action=action,
        value=json.loads(value_json) if value_json else {},
        source=source,
    )


__all__ = [
    "SCHEMA_SQL",
    "Backend",
    "SessionRow",
    "Event",
    "SetsState",
]
