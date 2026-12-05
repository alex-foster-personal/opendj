"""Round-trip control for spoke sync; public surface remains :mod:`apps.sync_hub.client`."""

from __future__ import annotations

import dataclasses
import logging
import sqlite3
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from apps.shared.state import db as state_db
from apps.shared.state import sync_stamp
from apps.sync_hub import (
    capabilities,
    client_progress,
    client_recovery,
    client_stale_copy,
    client_unlogged,
    digest_diff,
    engine,
    hub_answered,
    protocol,
    sync_set,
)
from apps.sync_hub.client_constants import (
    DIGEST_WORKER_PREFIX,
    MAX_ROUNDS,
    PULL_LIMIT,
    PUSH_BATCH_ROWS,
)
from apps.sync_hub.client_failures import SyncDigestMismatch, SyncStillMoving
from apps.sync_hub.client_hello import (
    SyncVersionMismatch,  # noqa: F401 - re-exported via apps.sync_hub.client
    say_hello,
    spoke_channel,
)
from apps.sync_hub.client_progress import SyncProgress
from apps.sync_hub.client_result import SyncResult
from apps.sync_hub.client_rounds import (
    _result_from_rounds,
    _Round,
    _watermark_after_hello,
)
from apps.sync_hub.client_sync_preview import forecast_reason, publish_forecast
from apps.sync_hub.client_transport_ops import (
    _fetch_hub_digest,
    _pull_in_chunks,
    _push_in_batches,
    _PushOutcome,
    _run_identity_repair,
    _transaction,
    state_db_path,
)
from apps.sync_hub.engine_identity_map import (
    IdentityRepairRequest,
    apply_hub_identity_rejects,
    load_identity_remap,
    prepare_spoke_identity,
)
from apps.sync_hub.rejected_rows import REASON_IDENTITY_REMAP_CONTRADICTED, begin_answer_log_tick
from apps.sync_hub.sync_timing import PhaseTimer, optional_span
from apps.sync_hub.transport import (
    HubTransport,
)

log = logging.getLogger("apps.sync_hub.client")

#: ``hub machine id -> (local overall, hub overall)`` of the inconclusive
#: comparison this process last reported at ERROR. The scheduler re-runs the
#: same comparison every tick; only a changed digest pair is news.
_reported_inconclusive: dict[str, tuple[str, str]] = {}


def _retired_stale_remaps(
    channel: HubTransport,
    conn: sqlite3.Connection,
    machine_id: str,
    hub_machine_id: str,
    digests: tuple[protocol.SyncDigest, protocol.SyncDigest] | None,
) -> list[tuple[str, str]]:
    """Retire stale remaps, or raise :class:`SyncStillMoving` if the proof moved."""
    try:
        return client_recovery.retire_stale_remaps(channel, conn, machine_id, hub_machine_id, digests)
    except client_recovery.RecoveryProofMoved as moved:
        raise SyncStillMoving(str(moved)) from moved


# ----- one round -------------------------------------------------------------


def _undelivered(offer: engine.Offer, push: _PushOutcome) -> bool:
    """True when the peer decided fewer rows than this machine offered.

    The peer's own conservation law: ``accepted + rejected + quarantined``
    equals the rows offered, so ``accepted + rejected`` short of the offer
    means rows were given to it and never decided. Read this way rather than
    off ``push.hub_quarantined`` on purpose -- that counter is ``None`` when
    the peer did not report, and "did not report" is not "reported zero"
    (private-path-redacted). A shortfall is measured from numbers the
    peer has always sent, so it also catches a peer that drops rows for a
    reason this build has no counter for.
    """
    shortfall = len(offer.rows) - (push.accepted + push.rejected)
    if shortfall <= 0:
        return False
    log.error(
        "the hub decided only %d of the %d row(s) this machine offered "
        "(%d accepted, %d rejected, %s reported quarantined); holding the "
        "push fence at its previous value so every row in this window is "
        "offered again. The hub cannot re-deliver them -- it writes no "
        "hub_changelog entry for a row it refused -- so repair them on the "
        "hub per hub engine-warn.log (`python -m apps.shared.state."
        "normalize_stamps --live` for stamp faults, `python -m "
        "apps.shared.state.backfill_content_hash --live` or `/fix-links` "
        "for identity holds, or resolve identity-duplicate losers).",
        push.accepted + push.rejected,
        len(offer.rows),
        push.accepted,
        push.rejected,
        "no" if push.hub_quarantined is None else push.hub_quarantined,
    )
    return True


def _one_round(
    channel: HubTransport,
    conn: sqlite3.Connection,
    machine_id: str,
    watermark: engine.Watermark,
    hub_generation: str,
    *,
    timer: PhaseTimer | None = None,
    hub_capabilities: Sequence[str] | None = None,
    reseed: bool = False,
) -> tuple[_Round, engine.Watermark]:
    """Offer what the fence selects, drain the hub, record the watermark.

    The fence (:func:`apps.sync_hub.engine.local_seq`) is read BEFORE the
    rows are selected, so a local write that commits during the round trip
    lands above it and is offered next time rather than falling into the gap
    that lost rows in round 1 (finding 3).

    What it records afterwards is
    :func:`apps.sync_hub.engine.settled_push_seq`, not the ceiling (round 5
    gate B1): a row this machine held back, or one the hub refused, must
    still be BELOW the fence when the next sync selects, or it is lost. A
    FULL offer's held rows have no changelog entry for a fence to stop
    below, so they are re-logged here instead, and a full offer the hub did
    not take in full is not recorded as complete at all -- its rows can
    predate ``local_changelog``, and then only another full offer reaches
    them.
    """
    ceiling = engine.local_seq(conn)
    offer = engine.spoke_push(conn, watermark=watermark, ceiling=ceiling)
    orphaned = offer.orphaned
    offer, _ = hub_answered.filter_offer(conn, watermark.peer, offer)
    _refuse_a_stale_remap_push(channel, conn, machine_id, watermark.peer, offer.rows)
    # ``reseed`` is True only on the first round after this sync saw the hub
    # go backwards; a restored hub forgot rows it held, so nothing is stale.
    client_stale_copy.refuse_a_stale_copy_push(channel, machine_id, watermark.peer, offer.rows, reseed=reseed)
    rows_to_push = list(offer.rows)
    offer_by_key = {(change.table, change.row_pk): change for change in rows_to_push}
    with optional_span(timer, "push"):
        push = _push_in_batches(
            channel,
            machine_id,
            rows_to_push,
            engine.machines_snapshot(conn),
            batch_rows=PUSH_BATCH_ROWS,
            reseed=reseed,
            identity_remap_pairs=(
                client_recovery.remap_pairs_the_offer_relies_on(conn, offer.rows)
                if capabilities.understands_identity_remap_precondition(hub_capabilities)
                else ()
            ),
        )
    if (
        not watermark.needs_full_offer
        and push.identity_remaps_contradicted
        and any(row.reason == REASON_IDENTITY_REMAP_CONTRADICTED for row in push.rejected_rows)
    ):
        raise SyncDigestMismatch(
            f"hub {watermark.peer} contradicted identity remap claims at apply time "
            f"(loser, survivor): {push.identity_remaps_contradicted}. Moved rows were "
            "rejected; nothing was re-keyed on the hub. Other rows may have been pushed. "
            "No repair attempted; ADR 04 c6. Keep the remap for a human decision "
            "about which rows belong to the loser or survivor.",
            progress=SyncProgress(watermark.peer, len(rows_to_push), push.accepted, push.rejected),
        )
    with optional_span(timer, "pull"):
        pull = _pull_in_chunks(
            channel,
            conn,
            machine_id,
            watermark.last_pull_seq,
            watermark.peer,
            limit=PULL_LIMIT,
        )
    was_full_offer = watermark.needs_full_offer
    # A refused push (apps.sync_hub.client_refusal) holds the fence exactly
    # like a shortfall, without the shortfall's stamp-repair advice.
    undelivered = push.refused or _undelivered(offer, push)
    settled = engine.Watermark(
        peer=watermark.peer,
        last_push_seq=engine.settled_push_seq(
            previous=watermark.last_push_seq,
            ceiling=ceiling,
            held_seq=offer.held_seq,
            undelivered=undelivered,
        ),
        last_pull_seq=pull.seq,
        # A full offer the hub did not take in full has NOT completed, and
        # ``needs_full_offer`` reads exactly this field. Its rows can predate
        # ``local_changelog``, so a fenced selection would never name the
        # refused ones again and the fence has no seq to stop below.
        last_sync_at=(None if (was_full_offer and undelivered) else sync_stamp.canonical_now()),
        peer_generation=hub_generation,
    )
    relogged = 0
    confirmed = 0
    repairs: list[IdentityRepairRequest] = []
    with _transaction(conn):
        hub_answered.record_not_newer(
            conn,
            watermark.peer,
            push.rejected_rows,
            offer_by_key=offer_by_key,
            accepted=push.accepted,
            rejected=push.rejected,
        )
        if push.identity_rejects:
            _, from_push = apply_hub_identity_rejects(conn, push.identity_rejects)
            repairs.extend(from_push)
        repairs.extend(pull.identity_repairs)
        if repairs:
            confirmed, _decided = _run_identity_repair(
                channel,
                conn,
                machine_id,
                watermark.peer,
                engine.machines_snapshot(conn),
                repairs,
                in_transaction=True,
            )
        if was_full_offer and offer.held:
            held_to_relog = engine.still_held_rows(conn, offer.held) if repairs else offer.held
            if held_to_relog:
                relogged = engine.relog_held(conn, held_to_relog, machine_id)
        engine.write_watermark(conn, settled)
    return (
        _Round(
            push=push,
            pull=pull,
            pushed=len(offer.rows),
            ceiling=ceiling,
            quarantined=offer.quarantined,
            orphaned=orphaned,
            relogged=relogged,
            identity_repairs=confirmed,
        ),
        settled,
    )


def _digests(
    channel: HubTransport,
    conn: sqlite3.Connection,
    machine_id: str,
    *,
    timer: PhaseTimer | None = None,
) -> tuple[protocol.SyncDigest, protocol.SyncDigest]:
    """This machine's digest and the hub's, in that order.

    The local one is computed inside one read transaction so it describes a
    single snapshot rather than several (ADR 08 point 6b). ``GET /digest``
    now requires registration like every other endpoint (round 3 finding
    R8), so ``machine_id`` travels on every call.

    The two run at the same time (LIBM-120 L6 round 5): each is a read of its
    own database, on its own machine, and neither depends on the other, so
    waiting for one before starting the other cost the sum, about 2 s + 2 s
    at 10,000 tracks, where the larger is enough. The hub request goes on a
    worker thread, which waits on the socket and releases the GIL, while this
    thread hashes the library on ``conn``, which never leaves it. Both
    failures propagate as themselves, and leaving the ``with`` joins the
    worker either way. ``local_digest`` times the spoke's hash on ``conn``;
    ``digest`` times the hub ``GET /digest`` fetch on the worker thread.
    The two spans are siblings and may overlap.
    """
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix=DIGEST_WORKER_PREFIX) as pool:
        remote = pool.submit(_timed_hub_digest, channel, machine_id, timer)
        with _transaction(conn), optional_span(timer, "local_digest"):
            local = protocol.sync_digest(conn)
        return local, remote.result()


def _timed_hub_digest(channel: HubTransport, machine_id: str, timer: PhaseTimer | None) -> protocol.SyncDigest:
    with optional_span(timer, "digest"):
        return _fetch_hub_digest(channel, machine_id)


def _still_moving(conn: sqlite3.Connection, round_: _Round, remote: protocol.SyncDigest) -> str | None:
    """Why this sync was not comparing two settled states, or None.

    Two ways a mismatch means "not finished yet" rather than "corrupt":

    * the hub's digest is taken at a seq ABOVE the one this spoke pulled to,
      so a third machine pushed during the round trip (round 2 finding 6b);
    * this machine's own changelog advanced past the push fence, so a local
      write landed mid-round-trip (round 2 finding N7).

    Both used to raise ``SyncDigestMismatch``, which ADR 04 c6 defines as
    corruption -- a corruption alarm that cleared itself on the next sync,
    which is exactly how a trustworthy signal stops being trusted.
    """
    if remote.seq > round_.pull.seq:
        return (
            f"the hub digest is taken at seq {remote.seq}, above the "
            f"{round_.pull.seq} this machine pulled to: another machine "
            f"pushed during the round trip"
        )
    # The round's own re-log (:func:`apps.sync_hub.engine.relog_held`) also
    # advances local_seq, and it is bookkeeping this sync wrote deliberately,
    # not evidence of a concurrent writer. Compared against ceiling PLUS the
    # entries this round wrote rather than against a seq re-read afterwards:
    # re-reading would swallow a genuine mid-sync write into the baseline and
    # turn ordinary concurrency into the ADR 04 c6 corruption alarm.
    settled_at = round_.ceiling + round_.relogged
    local_now = engine.local_seq(conn)
    if local_now > settled_at:
        return (
            f"this machine's changelog advanced from {settled_at} to "
            f"{local_now} during the round trip: a local write landed "
            f"mid-sync"
        )
    return None


# ----- settling ---------------------------------------------------------------


def _report_inconclusive(hub_machine_id: str, divergent: list[str], digest_pair: tuple[str, str]) -> None:
    """ERROR once per hub per digest pair; an unchanged pair is one INFO line."""
    if _reported_inconclusive.get(hub_machine_id) == digest_pair:
        log.info(
            "digest still differs from hub %s in tables %s, the same "
            "inconclusive (quarantine) comparison this process reported at "
            "ERROR; not repeated.",
            hub_machine_id,
            divergent,
        )
        return
    _reported_inconclusive[hub_machine_id] = digest_pair
    log.error(
        "digest differs from hub %s in tables %s, and every one of "
        "them EXCLUDED rows from the comparison (quarantine). The "
        "comparison is inconclusive, not divergent, so this is not "
        "the ADR 04 c6 alarm. See engine-warn.log for held rows and "
        "the remedy per hold reason (normalize_stamps only when stamp "
        "faults are present). If the repair ran on the HUB, run "
        "`python -m apps.sync_hub rotate --data-dir DIR` there before "
        "syncing again: this machine may have already pulled past the "
        "changelog entries those rows were skipped in.",
        hub_machine_id,
        divergent,
    )


@dataclasses.dataclass(frozen=True)
class _HubBuild:
    """Hello metadata used by every settle round of the same sync."""

    generation: str
    capabilities: Sequence[str] | None


def _settle_digest(  # noqa: PLR0913
    channel: HubTransport,
    conn: sqlite3.Connection,
    hub_machine_id: str,
    machine_id: str,
    hub_build: _HubBuild,
    watermark: engine.Watermark,
    rounds: list[_Round],
    digests: tuple[protocol.SyncDigest, protocol.SyncDigest],
    *,
    timer: PhaseTimer | None = None,
) -> tuple[list[_Round], engine.Watermark, protocol.SyncDigest, protocol.SyncDigest]:
    """Settle until the fence stops moving, bounded by :data:`MAX_ROUNDS`.

    Split out of :func:`run_sync` to keep its own branch count under the
    quality-gate mccabe limit (round 3 finding R6); ``digests`` is a pair
    rather than two more parameters for the same reason (ruff PLR0913/17).
    Not a repair pass: the same protocol runs each time and the same digest
    has to agree afterwards. What the loop removes is the false alarm --
    only a disagreement the fence CANNOT explain as in-flight writing is
    divergence, and a fleet that never stops writing gets its own error
    rather than the corruption one. ``rounds`` is mutated in place (and
    returned) so the caller's tally keeps growing across the whole sync.
    """
    local_digest, remote_digest = digests
    # A refused push leaves this machine holding rows the hub was not allowed
    # to take, so the two digests CANNOT agree and comparing them would raise
    # the corruption alarm on a billing state. The result says push_refused.
    while not rounds[-1].push.refused and local_digest.overall != remote_digest.overall:
        moving = _still_moving(conn, rounds[-1], remote_digest)
        if moving is None:
            divergent = local_digest.divergent_tables(remote_digest)
            excluded = local_digest.inconclusive_tables(remote_digest)
            if set(excluded) == set(divergent):
                _report_inconclusive(
                    hub_machine_id,
                    list(divergent),
                    (local_digest.overall, remote_digest.overall),
                )
                break
            samples = digest_diff.sample_divergence(
                channel,
                conn,
                machine_id,
                divergent,
                limit=digest_diff.DEFAULT_SAMPLE_LIMIT,
            )
            raise SyncDigestMismatch(
                digest_diff.format_mismatch_message(
                    hub_machine_id=hub_machine_id,
                    rounds=len(rounds),
                    divergent=divergent,
                    local_overall=local_digest.overall,
                    remote_overall=remote_digest.overall,
                    diffs=samples,
                ),
                diff=tuple(samples),
                digests=(local_digest, remote_digest),
            )
        if len(rounds) >= MAX_ROUNDS:
            raise SyncStillMoving(
                f"could not compare two settled states against hub "
                f"{hub_machine_id} within {MAX_ROUNDS} rounds: {moving}. "
                f"This is concurrent writing, not divergence; retry when "
                f"the fleet is quiescent."
            )
        log.info(
            "digest differs from hub %s but %s; settling with another "
            "round (%d run so far) before calling it divergence.",
            hub_machine_id,
            moving,
            len(rounds),
        )
        nxt, watermark = _one_round(
            channel,
            conn,
            machine_id,
            watermark,
            hub_build.generation,
            timer=timer,
            hub_capabilities=hub_build.capabilities,
        )
        rounds.append(nxt)
        local_digest, remote_digest = _digests(channel, conn, machine_id, timer=timer)
    return rounds, watermark, local_digest, remote_digest


def _refuse_a_stale_remap_push(
    channel: HubTransport,
    conn: sqlite3.Connection,
    machine_id: str,
    hub_machine_id: str,
    rows: list[protocol.RowChange],
) -> None:
    """Halt BEFORE a push that would carry a stale remap's moved rows.

    Runs inside every :func:`_one_round` over the exact offer it is about to
    push. Recovery cannot help here: a row the remap moved onto the survivor
    is indistinguishable from the survivor's own, so once the hub accepts it
    no retirement can take it back. Nothing is pushed; the ADR 04 c6 alarm
    is raised with the pairs a human has to decide. A remap is only ever
    removed together with the repair of its moved rows
    (:func:`apps.sync_hub.client_recovery.retire_stale_remaps`), so every
    persisted pair is still here to check.
    """
    spread = client_recovery.stale_remaps_the_offer_would_spread(channel, conn, machine_id, rows)
    if spread:
        raise SyncDigestMismatch(
            f"refusing to push to hub {hub_machine_id}: this sync's offer names "
            f"identity-remap survivor(s) whose remap the hub contradicts "
            f"(loser, survivor): {spread}. The remap moved the loser's rows onto "
            f"the survivor, so pushing would re-key them on the hub, and no "
            f"automatic recovery can tell a moved row from the survivor's own. "
            f"Nothing was pushed in this round. No repair attempted; ADR 04 c6. Decide per row "
            f"whether it belongs to the loser or the survivor, then delete the "
            f"pair from sync_identity_remap."
        )


def _inconclusive_tracks_digests(
    settled: tuple[list[_Round], engine.Watermark, protocol.SyncDigest, protocol.SyncDigest],
) -> tuple[protocol.SyncDigest, protocol.SyncDigest] | None:
    """The (local, hub) digests of a settle accepted as INCONCLUSIVE on ``tracks``.

    A remap loser this spoke still stores is held out of its ``tracks``
    digest and counted as quarantined, while the hub hashes it. When the
    loser has no children to diverge, ``tracks`` is the only differing table
    and :func:`_settle_digest` accepts it as unmeasured instead of raising.
    A refused push is a billing state, not a digest, so it names nothing.
    """
    rounds, _watermark, local_digest, remote_digest = settled
    if rounds[-1].push.refused or local_digest.overall == remote_digest.overall:
        return None
    if "tracks" not in local_digest.inconclusive_tables(remote_digest):
        return None
    return local_digest, remote_digest


def _settle_unlogged(  # noqa: PLR0913
    channel: HubTransport,
    conn: sqlite3.Connection,
    hub_machine_id: str,
    machine_id: str,
    hub_build: _HubBuild,
    watermark: engine.Watermark,
    rounds: list[_Round],
    digests: tuple[protocol.SyncDigest, protocol.SyncDigest],
    *,
    timer: PhaseTimer | None = None,
) -> tuple[list[_Round], engine.Watermark, protocol.SyncDigest, protocol.SyncDigest]:
    """Try one proven unlogged-row re-offer, through the ordinary guarded round."""
    try:
        return _settle_digest(
            channel,
            conn,
            hub_machine_id,
            machine_id,
            hub_build,
            watermark,
            rounds,
            digests,
            timer=timer,
        )
    except SyncDigestMismatch as mismatch:
        try:
            queued = client_unlogged.requeue_missing(channel, conn, machine_id, mismatch.digests)
        except client_recovery.RecoveryProofMoved as moved:
            raise SyncStillMoving(str(moved)) from moved
        if not queued:
            raise
        failed_settle = mismatch
    if len(rounds) >= MAX_ROUNDS:
        raise SyncStillMoving(
            f"Queued {queued} unlogged offer key(s); round budget exhausted. "
            "Earlier rounds remain committed; retry to deliver the durable queue."
        )
    try:
        nxt, watermark = _one_round(
            channel,
            conn,
            machine_id,
            engine.read_watermark(conn, hub_machine_id),
            hub_build.generation,
            timer=timer,
            hub_capabilities=hub_build.capabilities,
        )
        rounds.append(nxt)
        return _settle_digest(
            channel,
            conn,
            hub_machine_id,
            machine_id,
            hub_build,
            watermark,
            rounds,
            _digests(channel, conn, machine_id, timer=timer),
            timer=timer,
        )
    except SyncDigestMismatch as mismatch:
        mismatch.reoffered = True
        raise
    except client_stale_copy.SyncStaleTracks as stale:
        # The guarded recovery offer must keep the settled diagnosis that
        # exposed the stale copy, just like the ordinary mismatch path.
        raise stale from failed_settle


def _settle_or_recover(
    channel: HubTransport,
    conn: sqlite3.Connection,
    hub_machine_id: str,
    machine_id: str,
    hub_build: _HubBuild,
    watermark: engine.Watermark,
    rounds: list[_Round],
    *,
    timer: PhaseTimer | None = None,
) -> tuple[list[_Round], engine.Watermark, protocol.SyncDigest, protocol.SyncDigest, int]:
    """Fresh digests, one unlogged re-offer, then one proven stale-remap retirement.

    A settled mismatch, or a settle accepted as inconclusive on ``tracks``,
    asks :func:`apps.sync_hub.client_recovery.retire_stale_remaps` whether
    persisted identity remaps the hub contradicts explain every divergent
    row. If they do, it deletes them and applies the losers' hub bundles in
    the same write-locked transaction, so each loser and its children stand
    under their own ids again, and the state is settled once more against
    fresh digests: a mismatch there raises the ADR 04 c6 alarm. A divergence
    with any other cause changes nothing and the settle's own outcome
    stands. The fifth element is how many remaps were retired.
    """
    try:
        settled = _settle_unlogged(
            channel,
            conn,
            hub_machine_id,
            machine_id,
            hub_build,
            watermark,
            rounds,
            _digests(channel, conn, machine_id, timer=timer),
            timer=timer,
        )
    except SyncDigestMismatch as mismatch:
        retired = _retired_stale_remaps(channel, conn, machine_id, hub_machine_id, mismatch.digests)
        if not retired:
            # A library holding tracks the fleet dropped diverges on
            # ``tracks`` even when none of them was offered (a copy that
            # carried another machine's watermark). Name that cause and its
            # remedy instead of the bare alarm; any other cause still raises.
            client_stale_copy.raise_if_stale_library(channel, conn, machine_id, hub_machine_id, mismatch)
            raise
    else:
        # The settle already succeeded as inconclusive, so a proof the fleet
        # moved under keeps that outcome: the next round proves it again.
        # Raising here would turn a completed sync into a scheduler failure.
        try:
            retired = client_recovery.retire_stale_remaps(
                channel,
                conn,
                machine_id,
                hub_machine_id,
                _inconclusive_tracks_digests(settled),
            )
        except client_recovery.RecoveryProofMoved:
            retired = []
        if not retired:
            return (*settled, 0)
    settled = _settle_digest(
        channel,
        conn,
        hub_machine_id,
        machine_id,
        hub_build,
        engine.read_watermark(conn, hub_machine_id),
        rounds,
        _digests(channel, conn, machine_id, timer=timer),
        timer=timer,
    )
    return (*settled, len(retired))


def run_sync(
    data_dir: Path,
    hub_url: str,
    *,
    transport: HubTransport | None = None,
    name: str | None = None,
) -> SyncResult:
    """Sync this machine's state DB against the hub, once.

    Declared failures, all propagating as themselves (round 3 finding R7):

    * :class:`SyncDigestMismatch` -- the two sides settled and still disagree.
      Missing unlogged rows get one proven re-offer; stale remaps get the
      retirement described by :func:`_settle_or_recover`. Other divergence
      remains a hard stop.
    * :class:`SyncStillMoving` -- the fleet kept writing past the settle
      bound, so no two settled states could be compared. Concurrency, not
      corruption; retry when quiet. The same type is raised when stale-remap
      recovery proves the remaps stale but the hub or this spoke moved
      during that proof (OPEN-DJ-BE-91): keeping the remaps is correct, a
      scheduler halt is not.
    * :class:`SyncVersionMismatch` -- the hub speaks another ``WIRE_VERSION``.
    * :class:`SyncStaleTracks` -- the offer carries live tracks another
      machine wrote that the hub no longer holds: a stale or copied library
      (issue #4628). Raised before anything is pushed; the message names the
      ``stale-tracks`` remedy.
    * :class:`SyncTransportError` -- the hub was unreachable or answered with
      something unusable.
    * :class:`SyncApplyError` / :class:`SyncProtocolError` -- a row the merge
      refused, or a value that cannot be put on the wire. Raised engine-side
      while this spoke selects or applies rows. An unorderable STORED stamp
      is NOT one of these any more: it quarantines its own row and the sync
      completes (round 5). Live inferred-tier ``tracks`` rows with no
      ``content_hash`` and no normalizable ISRC are held the same way
      (CLOUDSYNC-07): they stay local so they cannot mint a path-tier PK,
      and identity-bearing rows still sync.

    A quarantine is reported, never raised: :attr:`SyncResult.quarantined`
    counts rows this machine could not offer, and the digest compares the
    SYNC-ELIGIBLE set, so two peers with identical eligible content converge
    even when one of them is holding a legacy row back.
    """
    channel = spoke_channel(data_dir, hub_url, transport)
    conn = state_db.open_rw(state_db_path(Path(data_dir)))
    begin_answer_log_tick()
    timer = PhaseTimer()
    rounds: list[_Round] = []
    try:
        hello = say_hello(channel, conn, Path(data_dir), name, timer)
        hub_machine_id = hello.hub_machine_id
        hub_seq = hello.hub_seq
        hub_generation = hello.hub_generation
        hub_capabilities = hello.hub_capabilities

        original_watermark = engine.read_watermark(conn, hub_machine_id)
        watermark, restored = _watermark_after_hello(hub_machine_id, hub_seq, hub_generation, original_watermark)
        needs_full_offer_at_start = watermark.needs_full_offer
        preview_reason = forecast_reason(original_watermark, restored=restored, now=datetime.now(UTC))
        if preview_reason is not None:
            with timer.span("preview"):
                publish_forecast(
                    channel,
                    conn,
                    Path(data_dir),
                    hello.machine_id,
                    watermark,
                    generation=hub_generation,
                    hub_seq=hub_seq,
                    reason=preview_reason,
                    previous_sync_at=original_watermark.last_sync_at,
                )
        if restored:
            # A restored hub lost rows it once answered as not newer; offer them again.
            hub_answered.forget_hub(conn, hub_machine_id)
        # Hashless inferred rows remain eligible as hash_pending. Local
        # content-identity duplicates remap their children onto
        # the LWW survivor before the offer so the digest matches the hub.
        # prepare_spoke_identity manages its own bounded per-batch
        # transactions (issue #3251); it must not be wrapped in one more
        # transaction here, or a 900+ row backlog is back to one giant one.
        # NFC twins collapse first: collapse_all owns its own transaction.
        twins_repaired = client_recovery.collapse_location_twins(conn)
        if sync_set.library_has_identity_keys(conn) or load_identity_remap(conn):
            prepare_spoke_identity(conn)

        first, watermark = _one_round(
            channel,
            conn,
            hello.machine_id,
            watermark,
            hub_generation,
            timer=timer,
            reseed=restored,
            hub_capabilities=hub_capabilities,
        )
        rounds.append(first)
        rounds, watermark, local_digest, remote_digest, remaps_dropped = _settle_or_recover(
            channel,
            conn,
            hub_machine_id,
            hello.machine_id,
            _HubBuild(hub_generation, hub_capabilities),
            watermark,
            rounds,
            timer=timer,
        )

        result = _result_from_rounds(
            rounds,
            machine_id=hello.machine_id,
            hub_machine_id=hub_machine_id,
            local_digest=local_digest,
            remote_digest=remote_digest,
            restored=restored,
            hub_quarantined=remote_digest.quarantined_rows,
            # Derived, not threaded through four signatures: _settle_digest
            # returns with the two overalls unequal exactly when it accepted
            # the comparison as inconclusive.
            digest_inconclusive=local_digest.overall != remote_digest.overall,
        )
        timings = timer.finish(result, needs_full_offer_at_start=needs_full_offer_at_start)
        return dataclasses.replace(
            result,
            timings=timings,
            location_twins_repaired=twins_repaired,
            stale_identity_remaps_dropped=remaps_dropped,
        )
    except Exception as exc:
        if isinstance(exc, (SyncDigestMismatch, SyncStillMoving)):
            exc.progress = client_progress.from_rounds(
                hub_machine_id,
                rounds,
                engine.read_watermark(conn, hub_machine_id),
                exc.progress,
            )
            exc.args = (
                client_progress.with_progress(str(exc), exc.progress, reoffered=getattr(exc, "reoffered", False)),
            )
        failure = timer.failed()
        log.info(
            "cloudsync sync failed timings hello_s=%.6f push_s=%.6f pull_s=%.6f "
            "digest_s=%.6f local_digest_s=%.6f preview_s=%.6f total_s=%.6f",
            failure.hello_s,
            failure.push_s,
            failure.pull_s,
            failure.digest_s,
            failure.local_digest_s,
            failure.preview_s,
            failure.total_s,
        )
        raise
    finally:
        conn.close()
