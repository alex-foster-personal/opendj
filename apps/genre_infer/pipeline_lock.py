"""Cross-process inference lock for genre runs."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path


# How long a run waits for another process's run on the same library before
# failing with InferenceBusy. A genre lane batch takes seconds; a CLI run of
# 500 tracks takes minutes.
CROSS_PROCESS_WAIT_S = 900.0


class InferenceBusy(RuntimeError):
    """Another run on the same library held the inference lock for longer than the wait."""


class InferenceLock:
    """Serializes inference runs on one library database.

    Overlapping runs would both see the same search-cache miss and both pay for
    it. In this process a re-entrant lock orders the threads (so the genre lane
    can take it before claiming and still call :func:`infer_tracks`); across
    processes (the engine and an operator's CLI) the outermost holder also keeps
    an EXCLUSIVE transaction open on a lock database beside the library. SQLite
    locks are portable, unlike POSIX file locks.
    """

    def __init__(self, lock_db: Path | None) -> None:
        self._local = threading.RLock()
        self._lock_db = lock_db
        self._depth = 0
        self._held: sqlite3.Connection | None = None

    def acquire(self, *, blocking: bool = True) -> bool:
        if not self._local.acquire(blocking=blocking):
            return False
        if self._depth == 0 and self._lock_db is not None:
            try:
                self._held = _hold_lock_db(self._lock_db, CROSS_PROCESS_WAIT_S if blocking else 0.0)
            except sqlite3.OperationalError as exc:
                self._local.release()
                if not blocking:
                    return False
                raise InferenceBusy(
                    f"another process held {self._lock_db} for over {CROSS_PROCESS_WAIT_S:.0f}s"
                ) from exc
        self._depth += 1
        return True

    def release(self) -> None:
        self._depth -= 1
        if self._depth == 0 and self._held is not None:
            self._held.close()  # closing ends the EXCLUSIVE transaction
            self._held = None
        self._local.release()

    def __enter__(self) -> InferenceLock:
        self.acquire()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


def _hold_lock_db(path: Path, wait_s: float) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=wait_s, isolation_level=None, check_same_thread=False)
    try:
        conn.execute("BEGIN EXCLUSIVE")
    except BaseException:
        conn.close()
        raise
    return conn


_INFERENCE_LOCKS: dict[str, InferenceLock] = {}
_INFERENCE_LOCKS_GUARD = threading.Lock()


def inference_lock(conn: sqlite3.Connection) -> InferenceLock:
    """The one :class:`InferenceLock` for ``conn``'s database file in this process."""
    row = conn.execute("PRAGMA database_list").fetchone()
    db = Path(row[2]).resolve() if row is not None and row[2] else None
    key = str(db) if db is not None else f"memory:{id(conn)}"
    with _INFERENCE_LOCKS_GUARD:
        if key not in _INFERENCE_LOCKS:
            lock_db = db.with_name(db.name + ".genre-lock") if db is not None else None
            _INFERENCE_LOCKS[key] = InferenceLock(lock_db)
        return _INFERENCE_LOCKS[key]
