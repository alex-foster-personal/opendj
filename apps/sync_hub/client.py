"""The spoke side: one full hello -> push -> pull -> digest round trip.

``run_sync`` is the whole spoke. It never repairs: if the two sides disagree
after a sync it raises :class:`SyncDigestMismatch` and stops, exactly as
ADR 04 c6 requires. A divergence means a bug in the merge, and a repair pass
would hide it behind data loss. The one carve-out is two defect classes whose
cause is PROVEN before anything changes (:mod:`apps.sync_hub.client_recovery`):
NFC location twins collapse before every offer, and a persisted identity
remap the hub contradicts is dropped and followed by one re-pull. Any other
mismatch still hard-stops.

Moving the bytes is :mod:`apps.sync_hub.transport`; the wire decoding,
batching and chunked HTTP calls are :mod:`apps.sync_hub.client_transport_ops`
(quality-gate file_size ratchet, round 4); the record a sync produces is
:mod:`apps.sync_hub.client_result` (same ratchet, round 5 final gate), and
the pure bookkeeping over a sync's rounds -- the per-round record, the
watermark the first round starts from, and the tally the last one produces
-- is :mod:`apps.sync_hub.client_rounds` (same ratchet, round 5 gate B1).
Round-trip control lives in :mod:`apps.sync_hub.client_orchestration`; this
module re-exports that stack because callers think of them as one surface.

Three things ADR 08 changed here:

* **Both directions are chunked** (point 6, round 1 finding A2). The push is
  split into :data:`PUSH_BATCH_ROWS` requests and the pull loops on the
  hub's ``has_more`` -- a first sync of the real library is 6.6 MB+ of JSON
  in one body otherwise, held twice in memory on each side.
* **The push fence is a local sequence number** (point 3, finding 3), read
  BEFORE the rows are selected and written only after they land. Nothing in
  a watermark is a wall clock any more.
* **A digest mismatch is only believed once both sides have stopped moving**
  (round 2 findings 6b and N7, round 3 finding R6). The hub reports the
  changelog seq its digest describes; if that is above what this spoke
  pulled, another machine pushed during the round trip, and if this machine's
  own changelog advanced past the push fence, a local write landed mid-sync.
  Either way the sync runs ANOTHER round and compares again rather than
  raising, and keeps settling until the fence stops moving, bounded by
  :data:`MAX_ROUNDS`. Round 2 raised ``SyncDigestMismatch`` for this -- a
  corruption alarm that cleared itself on the next sync. Round 3 settled
  exactly once, so a fleet writing across two round trips still raised it.
  A fleet that never settles now raises :class:`SyncStillMoving`, a DISTINCT
  type, so "concurrent" and "corrupt" never share a message.
* **A hub that went backwards is detected and recovered from** (point 4,
  finding A3, re-keyed by round 2 finding N6). ``hello`` reports the hub's
  GENERATION TOKEN, not its max seq: a spoke that sees a different token
  than the one it stored concludes the hub was restored from a Litestream
  point in time, logs loudly, drops both floors to zero and re-offers
  everything. The replay is safe because LWW rejects on equality, which
  round 1 proved under three consecutive replays. Round 2 inferred the
  restore from the hub's ``MAX(seq)`` going backwards, which a routine
  changelog prune also does -- and paid a full library re-offer for it.
"""
from __future__ import annotations

from apps.sync_hub import client_constants as _constants
from apps.sync_hub import client_orchestration as _orch
from apps.sync_hub import client_rounds as _rounds
from apps.sync_hub import client_transport_ops as _transport_ops
from apps.sync_hub import engine, protocol
from apps.sync_hub.client_result import SyncResult
from apps.sync_hub.client_stale_copy import SyncStaleTracks
from apps.sync_hub.transport import (
    API_PREFIX,
    DEFAULT_TIMEOUT_S,
    PUSH_TIMEOUT_S,
    HttpTransport,
    HubTransport,
    SyncTransportError,
)

MAX_ROUNDS = _constants.MAX_ROUNDS
PULL_LIMIT = _constants.PULL_LIMIT
PUSH_BATCH_ROWS = _constants.PUSH_BATCH_ROWS
DIGEST_WORKER_PREFIX = _constants.DIGEST_WORKER_PREFIX

SyncDigestMismatch = _orch.SyncDigestMismatch
SyncStillMoving = _orch.SyncStillMoving
SyncVersionMismatch = _orch.SyncVersionMismatch
_digests = _orch._digests
_report_inconclusive = _orch._report_inconclusive
_reported_inconclusive = _orch._reported_inconclusive
run_sync = _orch.run_sync

_watermark_after_hello = _rounds._watermark_after_hello
_pull_in_chunks = _transport_ops._pull_in_chunks
PUSH_BODY_MAX_BYTES = _transport_ops.PUSH_BODY_MAX_BYTES
state_db_path = _transport_ops.state_db_path

#: Engine-side failures re-exported onto the client surface so a caller of
#: :func:`run_sync` can catch them without importing the engine and protocol
#: modules (round 3 finding R7 / R4's engine-side raise-contract half).
#: :class:`SyncApplyError` is a row the merge refused. Round 5 narrowed
#: :class:`SyncProtocolError` to a value arriving OFF THE WIRE, or a local row
#: whose defect is not a stamp (a BLOB column, a column-count mismatch): a
#: STORED ``updated_at`` that cannot be ordered no longer raises here at all,
#: it quarantines that row (see :attr:`SyncResult.quarantined`). Both are part
#: of ``run_sync``'s declared contract and propagate as themselves.
SyncApplyError = engine.SyncApplyError
SyncProtocolError = protocol.SyncProtocolError

__all__ = [
    "API_PREFIX",
    "DEFAULT_TIMEOUT_S",
    "MAX_ROUNDS",
    "PULL_LIMIT",
    "PUSH_BATCH_ROWS",
    "PUSH_BODY_MAX_BYTES",
    "PUSH_TIMEOUT_S",
    "HttpTransport",
    "HubTransport",
    "SyncApplyError",
    "SyncDigestMismatch",
    "SyncProtocolError",
    "SyncResult",
    "SyncStaleTracks",
    "SyncStillMoving",
    "SyncTransportError",
    "SyncVersionMismatch",
    "run_sync",
    "state_db_path",
]
