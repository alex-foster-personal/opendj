"""Process-pool claim and drain loop for the analysis queue runner.

See ``apps.analysis.queue_runner`` for transaction and startup invariants.
"""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool

from . import queue_store
from .backends.base import AnalyzerBackend
from .pool import analyze_one
from .queue_runner_eligibility import already_current, batch_is_cancelled
from .queue_runner_settlement import (
    BackendUnavailable,
    _RunContext,
    settle_one,
)
from .worker_diagnostics import (
    pool_death_message,
    worker_exit_signals,
)


def effective_version(backend_cls: type[AnalyzerBackend]) -> str:
    """Producer version for skip checks, resolved before any worker spawn.

    ``LibrosaBackend.version`` is populated lazily inside ``analyze`` in the
    child; reading the class attribute in the parent would query for an empty
    version and re-analyze every item instead of skipping.
    """
    version = backend_cls.version
    if version:
        return version
    resolver = getattr(backend_cls, "_version", None)
    if callable(resolver):
        return str(resolver())
    return version


def fill_pool(
    ctx: _RunContext,
    pool: ProcessPoolExecutor,
    inflight: dict[Future, queue_store.QueueItem],
) -> None:
    """Claim and submit until the pool is full or the queue is empty.

    An item whose record already exists at the CURRENT producer version is
    settled as ``skipped`` here rather than submitted: that is the idempotent
    re-run promise, and settling it at claim time means the work is never
    started, not started and discarded.
    """
    summary = ctx.summary
    while len(inflight) < ctx.workers:
        item = queue_store.claim_next(ctx.conn, ctx.batch_id, runner_id=ctx.runner_id)
        if item is None:
            return
        if item.backend != ctx.backend_name:
            settled = queue_store.finish_item(
                ctx.conn,
                batch_id=ctx.batch_id,
                stable_id=item.stable_id,
                lane=item.lane,
                state=queue_store.ITEM_FAILED,
                reason=(f"runner backend {ctx.backend_name!r} does not match item backend {item.backend!r}"),
                claimed_by=ctx.runner_id,
            )
            if settled:
                summary.failed += 1
            continue
        if already_current(ctx.conn, item, ctx.backend_name, ctx.version):
            settled = queue_store.finish_item(
                ctx.conn,
                batch_id=ctx.batch_id,
                stable_id=item.stable_id,
                lane=item.lane,
                state=queue_store.ITEM_SKIPPED,
                reason=queue_store.SKIP_ALREADY_CURRENT,
                claimed_by=ctx.runner_id,
            )
            if not settled:
                # Cancelled between the claim and the skip check. Same rule
                # as a finished worker: the cancel wins.
                continue
            summary.skipped += 1
            if ctx.on_item is not None:
                ctx.on_item(item, queue_store.ITEM_SKIPPED)
            continue
        inflight[pool.submit(analyze_one, ctx.backend_cls, item.stable_id, item.file_path)] = item


def snapshot_workers(pool: ProcessPoolExecutor, seen: dict[int, object]) -> None:
    """Record the pool's worker processes while they are still reachable."""
    seen.update({p.pid: p for p in (getattr(pool, "_processes", None) or {}).values()})


def pump_pool(ctx: _RunContext, pool: ProcessPoolExecutor, seen: dict[int, object]) -> None:
    """Claim, submit and settle until the batch is empty or cancelled."""
    summary = ctx.summary
    inflight: dict[Future, queue_store.QueueItem] = {}
    while True:
        if batch_is_cancelled(ctx.conn, ctx.batch_id):
            summary.cancelled_midway = True
            return
        fill_pool(ctx, pool, inflight)
        snapshot_workers(pool, seen)
        if not inflight:
            return
        done, _ = wait(set(inflight), return_when=FIRST_COMPLETED)
        for fut in done:
            settle_one(ctx, fut, inflight.pop(fut))
        snapshot_workers(pool, seen)


def drain_pool(ctx: _RunContext, pool: ProcessPoolExecutor) -> None:
    """Pump the pool to empty, settling the batch's runner on every escape.

    ``seen_workers`` is why this is not one call: the stdlib exposes no
    public handle on the worker processes and ``shutdown`` drops the private
    one, so they are snapshotted while still reachable. Same reason as
    apps/analysis/pool.py -- a native crash (issue #1316's NULL instruction
    pointer, issue #1572's librosa SIGSEGV) produces no Python traceback at
    all, and the worker's exit SIGNAL is the only evidence of what happened.
    Without it a drain that hits one reports "A process in the process pool
    was terminated abruptly", which names neither the signal nor the cause.
    """
    conn, batch_id = ctx.conn, ctx.batch_id
    seen_workers: dict[int, object] = {}
    try:
        try:
            _pump_pool(ctx, pool, seen_workers)
        finally:
            snapshot_workers(pool, seen_workers)
            pool.shutdown(wait=True, cancel_futures=True)
    except BackendUnavailable:
        queue_store.clear_batch_runner(conn, batch_id)
        raise
    except BrokenProcessPool as exc:
        queue_store.release_running_items(conn, batch_id)
        queue_store.clear_batch_runner(conn, batch_id)
        raise RuntimeError(pool_death_message(worker_exit_signals(seen_workers.values()))) from exc
    except Exception:
        # Any other escape leaves this runner's claims uncommitted; hand them
        # back now instead of leaving them `running` until a takeover of this
        # exact batch, which a fresh enqueue never performs.
        queue_store.release_running_items(conn, batch_id)
        queue_store.clear_batch_runner(conn, batch_id)
        raise


# Test-visible aliases preserved from the pre-split module.
_effective_version = effective_version
_fill_pool = fill_pool
_pump_pool = pump_pool
_drain_pool = drain_pool
_snapshot_workers = snapshot_workers
