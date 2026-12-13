"""Reclaim free pages in state.db with a VACUUM at engine start.

STATE-17286. Superseded analysis rows are pruned in-engine (STATE-17), but SQLite
keeps freed pages inside the file: on the owner's machine 135,996 free pages of
4 KB (0.53 GB) sat in a 3.4 GB state.db. A VACUUM rewrites the file without
them.

It runs from :func:`apps.webui.server.sqlite_backend.make_backend` right after
the migration and before the backend, watchers or workers open a connection, so
in the normal case nothing else holds the database. Another process may still
have it open; the VACUUM then waits at most ``CFG.BUSY_MS`` for the lock and
gives up cleanly. Any failure (lock busy, disk full, any sqlite error) is
logged and startup continues.

The decision is the pure :func:`should_vacuum`; it runs only when the freelist
is large in both relative and absolute terms, so it rarely runs, and only when
the volume has room for the full temporary copy a VACUUM writes.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)


class CFG:
    #: Free pages must exceed this share of page_count.
    MIN_FREE_FRACTION: float = 0.15
    #: And the bytes reclaimed must be at least this many.
    MIN_RECLAIM_BYTES: int = 256 * 1024 * 1024
    #: Measured VACUUM throughput over live data (APFS clone of the owner's
    #: 3.56 GB state.db: 51.9 s for about 3.0 GB live, about 58 MB/s).
    VACUUM_MB_PER_S: float = 58.0
    #: Longest start-time stall we accept. A concurrent PR packs waveform data
    #: and cuts live data on big libraries 4 to 6x; after it lands the reclaim
    #: fits this budget and runs once. Until then big libraries defer it.
    MAX_START_SECONDS: float = 20.0
    #: Free disk on the volume must be at least this multiple of the db size
    #: (VACUUM writes a full temporary copy).
    DISK_HEADROOM_FACTOR: float = 1.2
    #: Lock wait before giving up.
    BUSY_MS: int = 2000
    #: Switch the file to incremental auto_vacuum during the rewrite so later
    #: prunes can use ``PRAGMA incremental_vacuum``.
    SET_INCREMENTAL_AUTO_VACUUM: bool = True


def estimated_vacuum_seconds(page_count: int, freelist_count: int, page_size: int) -> float:
    """VACUUM time scales with live data: (page_count - freelist_count) * page_size."""
    live_bytes = max(page_count - freelist_count, 0) * page_size
    return live_bytes / (CFG.VACUUM_MB_PER_S * 1024 * 1024)


def should_vacuum(
    page_count: int,
    freelist_count: int,
    page_size: int,
    free_disk_bytes: int,
    db_bytes: int,
) -> bool:
    if page_count <= 0 or freelist_count <= 0 or page_size <= 0:
        return False
    if freelist_count <= page_count * CFG.MIN_FREE_FRACTION:
        return False
    if freelist_count * page_size < CFG.MIN_RECLAIM_BYTES:
        return False
    if free_disk_bytes < db_bytes * CFG.DISK_HEADROOM_FACTOR:
        return False
    return estimated_vacuum_seconds(page_count, freelist_count, page_size) <= CFG.MAX_START_SECONDS


@dataclass(frozen=True)
class VacuumResult:
    ran: bool
    reason: str
    bytes_before: int = 0
    bytes_after: int = 0
    seconds: float = 0.0


def reclaim_free_pages(db_path: Path) -> VacuumResult:
    """VACUUM ``db_path`` when :func:`should_vacuum` says so. Never raises."""
    try:
        return _reclaim(Path(db_path))
    except Exception as exc:  # noqa: BLE001 - must never block startup
        log.warning("state-vacuum skipped after error: %s: %s", type(exc).__name__, exc)
        return VacuumResult(ran=False, reason=f"error: {exc}")


def _reclaim(db_path: Path) -> VacuumResult:
    if not db_path.is_file():
        return VacuumResult(ran=False, reason="missing")
    conn = sqlite3.connect(
        f"file:{db_path}?mode=rw",
        uri=True,
        isolation_level=None,
        timeout=CFG.BUSY_MS / 1000.0,
    )
    try:
        conn.execute(f"PRAGMA busy_timeout = {int(CFG.BUSY_MS)}")
        page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
        freelist = int(conn.execute("PRAGMA freelist_count").fetchone()[0])
        page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
        db_bytes = db_path.stat().st_size
        free_disk = shutil.disk_usage(db_path.parent).free
        if not should_vacuum(page_count, freelist, page_size, free_disk, db_bytes):
            estimate = estimated_vacuum_seconds(page_count, freelist, page_size)
            if estimate > CFG.MAX_START_SECONDS:
                # WARNING: the engine log drops INFO, and a deferred reclaim
                # is the one line that says why the file stayed big.
                log.warning(
                    "state.db reclaim deferred: ~%d s estimated, limit %d s, %d MB reclaimable",
                    round(estimate),
                    round(CFG.MAX_START_SECONDS),
                    freelist * page_size // (1024 * 1024),
                )
            return VacuumResult(ran=False, reason="below threshold", bytes_before=db_bytes)
        if CFG.SET_INCREMENTAL_AUTO_VACUUM:
            conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
        started = time.monotonic()
        try:
            conn.execute("VACUUM")
            # In WAL mode the rewritten pages land in the WAL; fold them back.
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error as exc:
            log.warning(
                "state-vacuum gave up: %s: %s (db %d bytes, %d free pages)",
                type(exc).__name__,
                exc,
                db_bytes,
                freelist,
            )
            return VacuumResult(ran=False, reason=f"sqlite: {exc}", bytes_before=db_bytes)
        seconds = time.monotonic() - started
    finally:
        conn.close()
    after = db_path.stat().st_size
    log.warning(
        "state-vacuum reclaimed: %d -> %d bytes (%d free pages) in %.1f s",
        db_bytes,
        after,
        freelist,
        seconds,
    )
    return VacuumResult(ran=True, reason="vacuumed", bytes_before=db_bytes, bytes_after=after, seconds=seconds)


__all__ = [
    "CFG",
    "VacuumResult",
    "estimated_vacuum_seconds",
    "reclaim_free_pages",
    "should_vacuum",
]
