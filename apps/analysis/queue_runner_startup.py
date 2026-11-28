"""Worker startup sizing for the analysis queue runner.

See ``apps.analysis.queue_runner`` for transaction and startup invariants.
"""

from __future__ import annotations

import logging
import sqlite3

from . import queue_store
from .queue import QueueError, runnable_sizing_inputs
from .worker_sizing import (
    HostCapacity,
    InsufficientMemoryError,
    size_workers_for_host,
)

log = logging.getLogger("apps.analysis.queue_runner")


def startup_workers(
    conn: sqlite3.Connection,
    batch_id: str,
    *,
    planned: int,
    band: str,
    host: HostCapacity | None = None,
    per_worker_budget_mb: float | None = None,
) -> int:
    """Re-check host capacity at pool startup against the duration band.

    The duration cap is the remaining items' band, or the stored band when
    no remaining duration is usable. It is not the admission worker count.
    Final width is min(current RAM, current CPU, that cap), so a freer host
    may widen and a tighter host may shrink. Logs the chosen number and why.
    Raises when even one worker will not fit.
    """
    from .admission import BAND_EMPTY

    batch = queue_store.get_batch(conn, batch_id)
    if batch is None:
        raise QueueError(f"no such batch {batch_id!r}")
    # Same item set as resume: deferred and cancelled items count, because a
    # resume can hand them to this pool while it is still draining.
    inputs = runnable_sizing_inputs(conn, batch)
    if inputs is None:
        # True-empty contract: nothing runnable means workers=0, band=empty.
        # Persist that plan and start no pool; the stored band is stale.
        log.info(
            "analysis pool startup: no runnable items for batch %s; 0 worker(s), band %s (planned %d)",
            batch_id,
            BAND_EMPTY,
            planned,
        )
        if planned != 0 or band != BAND_EMPTY:
            queue_store.set_batch_workers(conn, batch_id, workers=0, band=BAND_EMPTY)
        return 0
    cap, band_name, predicted = inputs
    try:
        sizing = size_workers_for_host(
            duration_cap=cap,
            host=host,
            per_worker_budget_mb=per_worker_budget_mb,
            predicted_peak_mb=predicted,
        )
    except InsufficientMemoryError as exc:
        raise QueueError(str(exc)) from exc
    if sizing.workers != planned:
        movement = "shrinks to" if sizing.workers < planned else "widens to"
        log.info(
            "analysis pool startup: planned %d worker(s) for batch %s; host capacity %s %d (%s)",
            planned,
            batch_id,
            movement,
            sizing.workers,
            sizing.reason,
        )
    else:
        log.info(
            "analysis pool startup: %s (batch %s, planned %d)",
            sizing.reason,
            batch_id,
            planned,
        )
    if sizing.workers != planned or band_name != band:
        queue_store.set_batch_workers(conn, batch_id, workers=sizing.workers, band=band_name)
    return sizing.workers


def abandon_failed_startup(conn: sqlite3.Connection, batch_id: str) -> None:
    """Drop a failed startup's lease without undoing a committed cancel.

    ``release_running_items`` only touches rows still marked running, so
    items a cancel already moved to cancelled stay cancelled.
    """
    queue_store.release_running_items(conn, batch_id)
    queue_store.requeue_batch_unless_cancelled(conn, batch_id)
    queue_store.clear_batch_runner(conn, batch_id)


# Test-visible aliases preserved from the pre-split module.
_startup_workers = startup_workers
_abandon_failed_startup = abandon_failed_startup
