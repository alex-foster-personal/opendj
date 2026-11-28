"""Record commit and per-track settlement for the analysis queue runner.

See ``apps.analysis.queue_runner`` for transaction and startup invariants.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass

from apps.shared.events import hub_registered
from apps.shared.events import publish as publish_engine_event

from . import queue_store
from .backends.base import AnalyzerBackend, TrackVanished
from .lane_enums import LaneContractError
from .lanes import parse_own_backend
from .queue import CascadeOutcome, QueueError
from .queue_effects import cascade_if_canonical
from .record import AnalysisRecord, RecordContractError
from .source_bytes import StaleSourceBytesError, assert_source_bytes_unchanged
from .store import upsert_record

#: ``analyze_one`` crosses a process boundary, so a per-track failure arrives
#: as ``"<ExceptionName>: <message>"`` and not as the exception. This is the
#: one class of failure in that string that is about the MACHINE rather than
#: the track: the analysis dependency closure, a model or a resampler is
#: absent, and every remaining item in the batch would meet it too. Recording
#: it per track would write a capability fault as a terminal per-track verdict
#: that ``resume`` can never undo.
_BACKEND_UNAVAILABLE: str = "BackendNotAvailable:"
_TRACK_VANISHED: str = f"{TrackVanished.__name__}:"


class BackendUnavailable(QueueError):
    """The batch stopped because the backend itself is not installable here.

    Separate from :class:`QueueError` so a caller can tell "this host cannot
    run this producer, fix the host and resume" from "this batch is
    malformed". Nothing is marked failed: the item that met it is back in
    ``pending`` and the rest were never attempted.
    """


@dataclass
class _RunContext:
    """Everything one drain's inner loop needs, gathered once.

    Exists so the claim loop and the completion handler are two short
    functions rather than one long one; the fields are the drain's identity,
    not options.
    """

    conn: sqlite3.Connection
    batch_id: str
    backend_cls: type[AnalyzerBackend]
    backend_name: str
    version: str
    runner_id: str
    workers: int
    summary: object
    on_item: Callable[[queue_store.QueueItem, str], None] | None


def commit_record(
    conn: sqlite3.Connection,
    *,
    batch_id: str,
    item: queue_store.QueueItem,
    record: AnalysisRecord,
    runner_id: str,
) -> list[CascadeOutcome] | None:
    """Write the record and finish the item in ONE transaction.

    Returns the cascade outcomes the write produced, computed inside the
    same transaction so a dependent lane can never be left un-re-queued by a
    crash between the write and the cascade.

    Returns ``None`` when the claim was taken away while the worker was
    analyzing -- a live ``/cancel`` -- and the whole transaction is rolled
    back. The record is discarded rather than written: a cancel that the
    worker's own settlement could undo is not a cancel, and the item would
    read ``done`` to a ``resume`` that must revisit it.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        # BEFORE the write, not after: upsert_record recomputes the canonical
        # pointer, and it reads analysis_stale while doing so. Clearing the
        # marker afterwards would leave the freshly recomputed record excluded
        # from its own pointer until some later write happened to recompute it
        # again -- the lane would look permanently unanalyzed while carrying a
        # perfectly good record.
        queue_store.clear_stale(
            conn,
            stable_id=item.stable_id,
            lane=item.lane,
            backend=record.backend,
            backend_version=record.backend_version,
        )
        assert_source_bytes_unchanged(conn, item.stable_id, item.claimed_audio_hash)
        # Cascade from what the row now holds: a refused untrusted grid was
        # replaced by the stored trusted one (UpsertResult.record).
        written = upsert_record(
            record,
            conn=conn,
            cascade=False,
            version_bump=False,
            publish_live_event=False,
        )
        outcomes: list[CascadeOutcome] = cascade_if_canonical(conn, written.record)
        settled = queue_store.finish_item(
            conn,
            batch_id=batch_id,
            stable_id=item.stable_id,
            lane=item.lane,
            state=queue_store.ITEM_DONE,
            claimed_by=runner_id,
        )
        if not settled:
            conn.execute("ROLLBACK")
            return None
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return outcomes


def settle_one(ctx: _RunContext, fut: Future, item: queue_store.QueueItem) -> None:
    """Turn one finished future into a terminal item state."""
    _, record, error = fut.result()
    summary = ctx.summary
    if error is not None:
        if error.startswith(_BACKEND_UNAVAILABLE):
            # Every sibling claim goes back too. They meet the same missing
            # capability, and a claim left `running` is only recovered by a
            # fresh-process takeover -- which is not what `resume` does, so
            # the batch would look permanently half-held.
            released = queue_store.release_running_items(ctx.conn, ctx.batch_id)
            queue_store.set_batch_state(ctx.conn, ctx.batch_id, queue_store.BATCH_QUEUED)
            raise BackendUnavailable(
                f"backend {ctx.backend_name!r} is not available on this host, "
                f"so batch {ctx.batch_id} stopped with {released} item(s) "
                f"returned to pending and nothing marked failed: {error}"
            )
        terminal_state = queue_store.ITEM_DEFERRED if error.startswith(_TRACK_VANISHED) else queue_store.ITEM_FAILED
        settled = queue_store.finish_item(
            ctx.conn,
            batch_id=ctx.batch_id,
            stable_id=item.stable_id,
            lane=item.lane,
            state=terminal_state,
            reason=error,
            claimed_by=ctx.runner_id,
        )
        if not settled:
            summary.discarded_on_cancel += 1
            return
        if terminal_state == queue_store.ITEM_DEFERRED:
            summary.deferred += 1
        else:
            summary.failed += 1
        if ctx.on_item is not None:
            ctx.on_item(item, terminal_state)
        return
    if record is None:
        raise QueueError(f"analyze_one returned neither a record nor an error for {item.stable_id}/{item.lane}")
    try:
        outcomes = commit_record(
            ctx.conn,
            batch_id=ctx.batch_id,
            item=item,
            record=record,
            runner_id=ctx.runner_id,
        )
    except (RecordContractError, LaneContractError, StaleSourceBytesError) as exc:
        # The producer emitted a record the contract refuses for THIS track
        # (live: a fitted beat 0.011 s past a frame-derived duration). The
        # commit rolled back, so the item fails with the breach as its reason
        # and the batch carries on; raising here took the whole drain down
        # and stranded every sibling claim as `running`.
        settle_failed(ctx, item, f"{type(exc).__name__}: {exc}")
        return
    if outcomes is None:
        # Cancelled while this worker was analyzing. The record was rolled
        # back with the settlement, so the item stays cancelled and a resume
        # runs it again rather than reading a done it never asked for.
        summary.discarded_on_cancel += 1
        return
    summary.cascade_outcomes.extend(outcomes)
    parsed_backend = parse_own_backend(record.backend)
    if parsed_backend is not None:
        payload = {"stable_id": record.stable_id, "lane": parsed_backend.lane}
        summary.committed.append(payload)
        if hub_registered():
            publish_engine_event("analysis.changed", payload)
    summary.completed += 1
    if ctx.on_item is not None:
        ctx.on_item(item, queue_store.ITEM_DONE)


def settle_failed(ctx: _RunContext, item: queue_store.QueueItem, reason: str) -> None:
    summary = ctx.summary
    settled = queue_store.finish_item(
        ctx.conn,
        batch_id=ctx.batch_id,
        stable_id=item.stable_id,
        lane=item.lane,
        state=queue_store.ITEM_FAILED,
        reason=reason,
        claimed_by=ctx.runner_id,
    )
    if not settled:
        summary.discarded_on_cancel += 1
        return
    summary.failed += 1
    if ctx.on_item is not None:
        ctx.on_item(item, queue_store.ITEM_FAILED)


# Test-visible aliases preserved from the pre-split module.
_commit_record = commit_record
_settle_one = settle_one
_settle_failed = settle_failed
