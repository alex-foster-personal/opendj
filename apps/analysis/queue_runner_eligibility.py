"""Skip and cancel gates for the analysis queue runner pool loop.

See ``apps.analysis.queue_runner`` for transaction and startup invariants.
"""

from __future__ import annotations

import sqlite3

from apps.analysis_key import key_guess
from apps.shared.state import analysis_range

from . import queue_store
from .canonical import dependency_stale_row
from .queue import QueueError


def batch_is_cancelled(conn: sqlite3.Connection, batch_id: str) -> bool:
    batch = queue_store.get_batch(conn, batch_id)
    if batch is None:
        raise QueueError(f"batch {batch_id!r} vanished mid-run")
    return batch.state == queue_store.BATCH_CANCELLED


def already_current(conn: sqlite3.Connection, item: queue_store.QueueItem, backend: str, version: str) -> bool:
    """Is there a usable record for this exact producer version already?

    Two conditions, and the second is the one that is easy to forget: the row
    must exist, AND the queue must not have marked it STALE. A record the
    dependency cascade invalidated exists at the current version and is
    precisely the thing that needs recomputing, so a skip check that only
    asked "does a row exist" would make every cascade re-queue a no-op and
    the dependent lane would never recover.

    A third, for a row no marker names: a key whose ``depends_on`` no longer
    matches the canonical beatgrid. Rows written before the cascade marked
    them (NATIVE-36) carry no marker, and skipping them left 20 of 31 tracks
    of one playlist with a blank key after their grids were re-analyzed.

    A fourth: a beatgrid made under another BPM range than the track's own
    (ANALYSIS-11723), so a "Re-analyze grid" order is not skipped.
    """
    row = conn.execute(
        "SELECT record_json FROM analysis WHERE stable_id = ? AND backend = ? AND backend_version = ?",
        (item.stable_id, backend, version),
    ).fetchone()
    if row is None:
        return False
    if (backend, version) in queue_store.stale_rows(conn, item.stable_id, item.lane):
        return False
    if key_guess.needs_guess_rerun(item.lane, row[0]):
        return False  # KEY-GUESS-01: a pre-guess decline re-runs once to gain its guess
    if analysis_range.needs_range_rerun(conn, item.stable_id, item.lane, row[0]):
        return False  # ANALYSIS-11723: the track's BPM range changed since this grid was made
    return not dependency_stale_row(conn, item.stable_id, item.lane, row[0])


# Test-visible aliases preserved from the pre-split module.
_batch_is_cancelled = batch_is_cancelled
_already_current = already_current
