"""Drain a persisted backfill batch across a spawned worker pool.

Spec `private-path-redacted` sections 3 and 4; lane brief
`private-path-redacted` item 4. Requirement NATIVE-10.

The one invariant everything else here exists to protect:

    THE RECORD WRITE AND THE ITEM'S MOVE TO ``done`` ARE ONE TRANSACTION.

Because they are, a kill can land in exactly two places and no third:

* before the commit -- the record is absent and the item is still
  ``running``. A fresh process returns it to ``pending`` and runs it once.
* after the commit -- the record is present and the item is ``done``. A
  fresh process never touches it, and never counts it twice.

There is no window in which a record exists under an item that still reads
as pending (which would double-count on resume) and none in which an item
reads as done with no record behind it (a torn record: partial write visible
as complete). That is what makes the process-restart arm of the resume test
a real test rather than a same-process one wearing a costume.

Concurrency comes from the batch row, which the admission rule wrote. At
pool startup this module RE-CHECKS host capacity (NATIVE-32). Final width
is min(current RAM, current CPU, the remaining items' duration band), using
the stored band only when no remaining duration is usable. The admission
worker count is not that band: it may already be an earlier RAM or CPU
limit. Startup may shrink or widen the plan, logs the chosen number and
why, and raises when not even one worker fits. That refusal clears the
batch lease so a later run can retry. A batch whose plan says zero workers
runs nothing rather than defaulting to one.

-Claude
-Cursor
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from . import queue_store
from ._warmup_lock import ensure_owned_numba_cache_dir
from .backends.base import AnalyzerBackend
from .jit_warmup import raise_if_warmup_refused, warm_backend_jit
from .pool import spawn_pool
from .queue import CascadeOutcome, QueueError, enqueue
from .queue_cascade_note import cascade_note
from .queue_runner_eligibility import _already_current  # noqa: F401
from .queue_runner_pool import _drain_pool, _effective_version, _pump_pool  # noqa: F401
from .queue_runner_settlement import (
    BackendUnavailable,
    _commit_record,  # noqa: F401
    _RunContext,
    _settle_one,  # noqa: F401
)
from .queue_runner_startup import _abandon_failed_startup, _startup_workers
from .worker_sizing import HostCapacity

__all__ = [
    "BackendUnavailable",
    "RunSummary",
    "drain",
    "run_batch",
]


@dataclass
class RunSummary:
    """What one drain did. Every number here is counted, never inferred."""

    batch_id: str
    runner_id: str
    workers: int
    released_on_takeover: int = 0
    completed: int = 0
    skipped: int = 0
    failed: int = 0
    deferred: int = 0
    #: Results thrown away because `/cancel` took the claim while the worker
    #: was still analyzing. Counted, never folded into completed or failed:
    #: the work happened and its output was deliberately discarded.
    discarded_on_cancel: int = 0
    cancelled_midway: bool = False
    cascade_outcomes: list[CascadeOutcome] = field(default_factory=list)
    cascade_batch_id: str | None = None
    #: Own-lane records committed this drain, relayed to the engine hub by the parent process.
    committed: list[dict[str, str]] = field(default_factory=list)


def run_batch(
    conn: sqlite3.Connection,
    batch_id: str,
    *,
    backend_cls: type[AnalyzerBackend],
    runner_id: str | None = None,
    on_item: Callable[[queue_store.QueueItem, str], None] | None = None,
    cascade_resolver: Callable[..., Sequence[object]] | None = None,
    host: HostCapacity | None = None,
) -> RunSummary:
    """Drain ``batch_id`` until it is empty or cancelled.

    ``backend_cls`` is the CLASS, not a name: a spawned worker imports it by
    reference rather than re-reading a registry only the parent populated
    (the reason :func:`apps.analysis.pool.run_pool` does the same).

    ``host`` is an optional NATIVE-32 test seam; production leaves it unset
    so startup re-reads live available memory and CPU.
    """
    queue_store.ensure_queue_tables(conn)
    batch = queue_store.get_batch(conn, batch_id)
    if batch is None:
        raise QueueError(f"no such batch {batch_id!r}")
    if batch.state == queue_store.BATCH_CANCELLED:
        raise QueueError(f"batch {batch_id!r} is cancelled; resume it before running it")
    rid = runner_id or queue_store.new_runner_id()
    summary = RunSummary(batch_id=batch_id, runner_id=rid, workers=batch.workers)

    try:
        summary.released_on_takeover = queue_store.take_batch_runner(
            conn, batch_id, runner_id=rid, runner_pid=os.getpid()
        )
    except RuntimeError as exc:
        raise QueueError(str(exc)) from exc
    if batch.workers < 1:
        queue_store.set_batch_state(conn, batch_id, queue_store.BATCH_DONE)
        queue_store.clear_batch_runner(conn, batch_id)
        return summary

    try:
        version = _effective_version(backend_cls)
        backend_name = backend_cls.name
        owned_cache = ensure_owned_numba_cache_dir()
        warmup = warm_backend_jit(
            backend_cls,
            backend_name=backend_name,
            purge_stale=owned_cache is not None,
        )
        raise_if_warmup_refused(warmup)
        # Size AFTER warm-up: first-run JIT compilation can hold resident
        # memory, so capacity read before it would overstate what the pool
        # can use. Nothing that allocates sits between this read and the pool.
        workers = _startup_workers(
            conn,
            batch_id,
            planned=batch.workers,
            band=batch.band,
            host=host,
        )
        summary.workers = workers
        pool = spawn_pool(workers) if workers > 0 else None
    except Exception:
        # take_batch_runner already marked this batch running under this
        # pid. A memory refusal, a cache or JIT failure, or pool creation
        # must drop that lease, or a later process cannot retry until this
        # one exits. A cancel that committed first stays cancelled.
        _abandon_failed_startup(conn, batch_id)
        raise
    ctx = _RunContext(
        conn=conn,
        batch_id=batch_id,
        backend_cls=backend_cls,
        backend_name=backend_name,
        version=version,
        runner_id=rid,
        workers=workers,
        summary=summary,
        on_item=on_item,
    )
    if pool is not None:
        _drain_pool(ctx, pool)

    if summary.cancelled_midway:
        queue_store.clear_batch_runner(conn, batch_id)
        return summary
    counts = queue_store.counts_by_state(conn, batch_id)
    if counts[queue_store.ITEM_PENDING] == 0 and counts[queue_store.ITEM_RUNNING] == 0:
        queue_store.set_batch_state(conn, batch_id, queue_store.BATCH_DONE)
    queue_store.clear_batch_runner(conn, batch_id)
    if cascade_resolver is not None:
        summary.cascade_batch_id = _enqueue_cascade(
            conn, summary.cascade_outcomes, cascade_resolver, parent_batch_id=batch_id
        )
    return summary


def _enqueue_cascade(
    conn: sqlite3.Connection,
    outcomes: Sequence[CascadeOutcome],
    resolver: Callable[..., Sequence[object]],
    *,
    parent_batch_id: str,
) -> str | None:
    """Enqueue one follow-up batch for everything the cascade invalidated."""
    requeued = [o for o in outcomes if o.requeued]
    if not requeued:
        return None
    lanes = {o.lane for o in requeued}
    if len(lanes) != 1:
        raise QueueError(
            f"cascade spans lanes {sorted(lanes)}; enqueue one batch per lane "
            "so each is budgeted under its own memory model"
        )
    lane = next(iter(lanes))
    candidates = resolver(conn, sorted({o.stable_id for o in requeued}), lane=lane)
    if not candidates:
        return None
    return enqueue(
        conn,
        list(candidates),  # type: ignore[arg-type]
        note=cascade_note(lane, parent_batch_id),
    ).batch_id


def drain(
    conn: sqlite3.Connection,
    batch_id: str,
    *,
    backend_for_lane: Callable[[str], type[AnalyzerBackend]],
    cascade_resolver: Callable[..., Sequence[object]] | None = None,
    max_batches: int = 8,
) -> list[RunSummary]:
    """Run a batch and every follow-up batch its cascade produced.

    Bounded by ``max_batches`` and raises when the bound is hit: an
    unbounded loop over a cascade that keeps re-queueing itself is a hang,
    and a hang reported as success is worse than a raise.
    """
    summaries: list[RunSummary] = []
    next_batch: str | None = batch_id
    while next_batch is not None:
        if len(summaries) >= max_batches:
            raise QueueError(f"cascade did not settle within {max_batches} batches; last batch {next_batch}")
        items = queue_store.list_items(conn, next_batch, limit=1)
        if not items:
            break
        summary = run_batch(
            conn,
            next_batch,
            backend_cls=backend_for_lane(items[0].lane),
            cascade_resolver=cascade_resolver,
        )
        summaries.append(summary)
        next_batch = summary.cascade_batch_id
    return summaries
