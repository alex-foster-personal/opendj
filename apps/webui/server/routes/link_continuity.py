"""B2BSLO-05: the engine side of the B2B continuity recorder (contract: apps/b2b_sync/link_continuity.py).

``POST /api/v1/link/continuity/samples`` takes a ``ContinuityBatchIn`` from this engine's own page
(``link-continuity.svelte.ts``, about once a second while a B2B Link session runs), stamps every
sample with a monotonic ``seq``, the posting ``page_id`` and this engine's Link host time on
receipt (``received_link_us``), and keeps it in a bounded in-memory ring (``RING_CAPACITY``;
the oldest are evicted and counted).

``GET /api/v1/link/continuity?since_seq=N&limit=M`` answers the samples with ``seq > N``, oldest
first, at most ``M``, plus a ``summary`` scored by the same helpers the soak uses
(``following_phase_errors`` / ``percentiles`` / ``gaps``). ``since_seq=0`` means "from the oldest
sample still kept"; rows already evicted are counted in ``missed``, never silently skipped. A
``since_seq`` past ``seq_head`` is refused 409 (the engine restarted and its ``ring_id`` changed).
Agent parity: MCP ``b2b_continuity``, CLI ``opendj link_continuity``. Both routes answer 403
while the ``link.tempo_sync`` flag is off, like every ``/link`` route.
"""

from __future__ import annotations

import threading
import uuid
from collections import Counter, OrderedDict, deque
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, TypeAdapter

from apps.ableton_link.link_clock import link_now_us
from apps.b2b_sync.http import (
    GAP_PERF_KINDS,
    PHASE_ERROR_P95_MAX_MS,
    ContinuityBatchIn,
    ContinuitySample,
    following_phase_errors,
    gaps,
    percentiles,
)

from .link_tempo import _refuse_when_off

router = APIRouter(prefix="/link/continuity", tags=["link"])
MOUNT_UNDER_API_PREFIX = True

#: About 7 h of 4 Hz phase samples from one page, ~100 bytes each in memory.
RING_CAPACITY = 100_000
#: Batch ids remembered for replay detection. A page retries only its ONE pending batch, so any
#: replay is of a very recent batch; this is hours of 1 Hz flushes.
SEEN_BATCHES = 16_384
_STATE_KEY = "link_continuity_ring"
_STATE_LOCK = threading.Lock()
_SAMPLE = TypeAdapter(ContinuitySample)
_TEMPO_KINDS = ("tempo_proposed", "tempo_seen", "tempo_applied")


class ContinuityAcceptedOut(BaseModel):
    accepted: int
    #: The ``seq`` of the last sample this engine holds (0 before the first).
    seq_head: int
    #: True when this (page_id, batch_id) was already stored: a retry whose first answer was lost.
    #: Nothing is stored again; ``accepted`` repeats the first answer's count.
    replayed: bool


class ContinuityWindowOut(BaseModel):
    #: Changes when the engine restarts (seq starts again at 1).
    ring_id: str
    seq_head: int
    #: ``seq`` of the oldest sample still kept, or null while the ring is empty.
    oldest_seq: int | None
    #: Samples evicted by the ring bound since the engine started.
    evicted: int
    #: Samples with ``seq > since_seq`` that were evicted before this read (a hole in the window).
    missed: int
    #: Per page id, samples the PAGE dropped from its own bounded queue before posting (only pages
    #: that dropped any; a page with no drops is absent).
    dropped_by_pages: dict[str, int]
    #: Pass as the next ``since_seq`` to page forward (== since_seq when nothing was returned).
    next_since_seq: int
    #: Each sample as posted, plus ``seq``, ``page_id`` and ``received_link_us``.
    samples: list[dict[str, Any]]
    counts: dict[str, int]
    summary: dict[str, Any]


class ContinuityRing:
    """Bounded, thread-safe store of stamped samples; ``seq`` is monotonic from 1."""

    def __init__(self, capacity: int) -> None:
        if capacity <= 0:
            raise ValueError(f"ring capacity must be positive, got {capacity}")
        self.ring_id = uuid.uuid4().hex
        self._rows: deque[dict[str, Any]] = deque(maxlen=capacity)
        self._seq_head = 0
        self._dropped_by_pages: Counter[str] = Counter()
        #: (page_id, batch_id) -> samples accepted, oldest first, bounded by SEEN_BATCHES.
        self._seen: OrderedDict[tuple[str, str], int] = OrderedDict()
        self._lock = threading.Lock()

    def append(self, batch: ContinuityBatchIn, received_link_us: int) -> tuple[int, int, bool]:
        """Store a batch once: a replayed (page_id, batch_id) stores nothing and answers the first count."""
        key = (batch.page_id, batch.batch_id)
        with self._lock:
            if key in self._seen:
                return self._seen[key], self._seq_head, True
            for sample in batch.samples:
                self._seq_head += 1
                row = sample.model_dump()
                row.update(seq=self._seq_head, page_id=batch.page_id, received_link_us=received_link_us)
                self._rows.append(row)
            if batch.dropped:  # only pages that lost samples: every reload is a new page_id
                self._dropped_by_pages[batch.page_id] += batch.dropped
            self._seen[key] = len(batch.samples)
            while len(self._seen) > SEEN_BATCHES:
                self._seen.popitem(last=False)
            return len(batch.samples), self._seq_head, False

    def window(self, since_seq: int, limit: int) -> dict[str, Any]:
        with self._lock:
            if since_seq > self._seq_head:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "since_seq_ahead",
                        "message": f"since_seq {since_seq} is past seq_head {self._seq_head}: the engine restarted "
                        f"(ring_id is now {self.ring_id}); read again from since_seq=0",
                        "ring_id": self.ring_id,
                        "seq_head": self._seq_head,
                    },
                )
            oldest = self._rows[0]["seq"] if self._rows else None
            first_kept = oldest if oldest is not None else self._seq_head + 1
            skip = max(0, since_seq - first_kept + 1)
            rows = [dict(row) for _, row in zip(range(skip + limit), self._rows, strict=False)][skip:]
            evicted = self._seq_head - len(self._rows)
            dropped = dict(self._dropped_by_pages)
            head = self._seq_head
        return {
            "ring_id": self.ring_id,
            "seq_head": head,
            "oldest_seq": oldest,
            "evicted": evicted,
            "missed": max(0, first_kept - 1 - since_seq),
            "dropped_by_pages": dropped,
            "next_since_seq": rows[-1]["seq"] if rows else since_seq,
            "samples": rows,
            "counts": dict(Counter(row["kind"] for row in rows)),
            "summary": summarize(rows),
        }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The window scored by the contract's helpers; null wherever nothing was measured."""
    samples = [_SAMPLE.validate_python(row) for row in rows]
    phase = percentiles(following_phase_errors(samples, []))
    gap_kinds = Counter(gap.perf_kind for gap in gaps(samples))
    return {
        "phase_error_following_ms": {
            "n": phase.n,
            "p50": phase.p50,
            "p95": phase.p95,
            "p99": phase.p99,
            "max": phase.max,
        },
        "phase_error_p95_max_ms": PHASE_ERROR_P95_MAX_MS,
        "phase_error_p95_ok": None if phase.p95 is None else phase.p95 <= PHASE_ERROR_P95_MAX_MS,
        "gaps_by_perf_kind": {kind: gap_kinds.get(kind, 0) for kind in GAP_PERF_KINDS},
        "gaps": sum(gap_kinds.values()),
        "tempo_samples": {kind: sum(1 for s in samples if s.kind == kind) for kind in _TEMPO_KINDS},
        "note": "drop windows are not known to one engine, so phase errors include them; the soak scores with partitions",
    }


def _ring(request: Request) -> ContinuityRing:
    with _STATE_LOCK:
        ring = getattr(request.app.state, _STATE_KEY, None)
        if ring is None:
            ring = ContinuityRing(RING_CAPACITY)
            setattr(request.app.state, _STATE_KEY, ring)
        if not isinstance(ring, ContinuityRing):
            raise TypeError(f"app.state.{_STATE_KEY} is {type(ring).__name__}, not a ContinuityRing")
        return ring


@router.post("/samples", response_model=ContinuityAcceptedOut, status_code=202)
def api_link_continuity_samples(request: Request, body: ContinuityBatchIn) -> dict[str, Any]:
    _refuse_when_off(request)
    accepted, head, replayed = _ring(request).append(body, link_now_us())
    return {"accepted": accepted, "seq_head": head, "replayed": replayed}


@router.get("", response_model=ContinuityWindowOut)
def api_link_continuity(
    request: Request,
    since_seq: int = Query(ge=0, description="Return samples with seq > since_seq; 0 = from the oldest kept"),
    limit: int = Query(ge=1, le=RING_CAPACITY, description="At most this many samples, oldest first"),
) -> dict[str, Any]:
    _refuse_when_off(request)
    return _ring(request).window(since_seq, limit)
