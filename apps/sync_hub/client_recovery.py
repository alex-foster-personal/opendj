"""Spoke-side recovery from the two proven causes of a permanent digest brick.

Neither is a repair pass in the ADR 04 c6 sense. Each acts only on one
defect class whose cause is established BEFORE anything changes, and every
other divergence still raises ``SyncDigestMismatch`` exactly as before
(private-path-redacted ADR slug ``cloudsync-identified-brick-recovery``). Both
reproduced on the Air, Sun 27 Sep 2026:

* **NFC location twins** (round 2 finding N2, round 3 finding R3). A legacy
  NFD ``track_locations`` row and its NFC twin are one file under two
  spellings. The hub collapsed them on arrival; a spoke that wrote the pair
  kept both, so its ``track_locations`` digest never matched again.
  :func:`collapse_location_twins` runs
  :mod:`apps.shared.state.normalize_locations`, the repair path that module
  was written to be, before EVERY offer. It makes the same LWW decision the
  hub already made, so it cannot disagree with the fleet.
* **Stale persisted identity remaps.** A ``sync_identity_remap`` row says
  loser -> survivor, so this spoke holds the loser out of its offer and
  digest and moves the loser's children onto the survivor. When the HUB
  counts that loser as an independent, sync-eligible track, the remap
  contradicts hub identity authority (ADR-0074) and the spoke can never
  converge. :func:`stale_identity_remaps` asks the hub for exactly that
  evidence (loser AND survivor both live there). Only a remap the hub
  contradicts is retired, only when the remaps explain every divergent row,
  and only in one write-locked transaction that proves it and repairs it
  together (:func:`retire_stale_remaps`). A mismatch with any second cause
  keeps them and raises as before.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import sqlite3
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from apps.shared.state import normalize_locations
from apps.sync_hub import capabilities, digest_diff, engine
from apps.sync_hub.client_transport_ops import (
    _fetch_hub_digest,
    _machines_from,
    _rows_from,
    _transaction,
)
from apps.sync_hub.digest_projection import agreement_values
from apps.sync_hub.engine_identity_map import (
    _remove_remap_loser,
    effective_identity_remap,
    load_identity_remap,
)
from apps.sync_hub.protocol import (
    MEMBERSHIP_TABLE,
    RowChange,
    SyncDigest,
    canonical_row,
    lww_key,
    pk_columns,
    sync_digest,
    table_columns,
)
from apps.sync_hub.transport import API_PREFIX, HubTransport, SyncTransportError

#: ``table -> {pk: GET /rows sample}``, fetched once per recovery decision.
HubRows = dict[str, dict[tuple[str, ...], digest_diff.HubRowSample]]
#: ``(table, pk)`` of one row.
RowKey = tuple[str, tuple[str, ...]]

#: Loser ids per identity-repair ``GET /pull``. nginx's default request line
#: is 8 KiB; 161 forty-char ids in one query (Sentry OPEN-DJ-BE-91) overflow
#: that and either 414 or silently truncate the bundle, so recovery then
#: keeps every remap. 32 ids stay around 2 KiB plus machine_id.
BUNDLE_STABLE_IDS_PER_GET: int = 32
log = logging.getLogger(__name__)

#: Keep-path Sentry title (OPEN-DJ-BE-78) listed every pair. Three examples
#: name the shape; the count and refusal are the operator-facing facts.
_KEPT_STALE_REMAP_EXAMPLES = 3


def kept_stale_remap_message(
    stale: Sequence[tuple[str, str]], refusal: str
) -> str:
    """Count, refusal, and a bounded sample -- never the full remap list.

    A keep is CLOUDSYNC-07's designed refusal, not a crash. The engine
    warning log forwards ERROR to Sentry; this message is logged WARNING.
    """
    examples = list(stale[:_KEPT_STALE_REMAP_EXAMPLES])
    return (
        f"kept {len(stale)} stale identity remap(s): {refusal}. "
        f"Examples: {examples}."
    )


class RecoveryProofMoved(RuntimeError):
    """Hub or local state moved while proving stale remaps. Not corruption.

    Distinct from ``SyncDigestMismatch``: a later quiet sync must retry,
    so the scheduler must not halt (ADR 04 c6 is for a settled second cause).
    """


class _BundleChunksDisagree(RuntimeError):
    """Two bundle chunks served different copies of one row: the hub moved."""


@dataclasses.dataclass(frozen=True)
class _Refusal:
    """Why a retirement was refused. ``moved`` alone decides retry versus halt.

    ``moved`` is set where the hub or local move is detected, never parsed
    back out of ``reason``, which is for the log line only.
    """

    reason: str
    #: Concurrency (a later quiet sync retries), not a second settled cause.
    moved: bool


@dataclasses.dataclass(frozen=True)
class _Evidence:
    """Everything a retirement was proven against, re-checked under its lock."""

    #: The whole persisted remap map when the proof began.
    persisted: Mapping[str, str]
    #: The settle's local digest, and the tables it found divergent.
    measured: SyncDigest
    divergent: Sequence[str]
    #: The pairs the hub contradicts, and what the hub served for them.
    stale: list[tuple[str, str]]
    hub_rows: HubRows
    bundle: Mapping[str, Any]


# ----- NFC location twins -----------------------------------------------------


def collapse_location_twins(conn: sqlite3.Connection) -> int:
    """Collapse NFD/NFC ``track_locations`` twins before the offer.

    Returns the number of twin GROUPS collapsed, each of which deleted at
    least one loser (0 on a clean library). A lone NFD row rewritten NFC in
    place is repaired too but is not a twin, so it is logged, not counted. A
    group holding an unorderable stamp is left alone and reported:
    hard-deleting on a comparison that was never made is the loss
    ``normalize_locations`` refuses, and the brick it leaves is loud, bounded
    and fixed by one command. A collision chain is left alone and reported
    too (:func:`normalize_locations.collision_chains`). The unlocked
    :func:`normalize_locations.scan` only decides whether to take the write
    lock; the winners are elected again under it by
    :func:`normalize_locations.collapse_all`.
    """
    quarantined = normalize_locations.quarantined_groups(conn)
    if quarantined:
        log.error(
            "%d track_locations NFC twin group(s) hold an unorderable stamp and "
            "were NOT collapsed; run `python -m apps.shared.state.normalize_stamps "
            "--live` on this machine, then sync again. Example location ids: %s",
            len(quarantined),
            [member.location_id for member in quarantined[0]],
        )
    chains = normalize_locations.collision_chains(conn)
    if chains:
        log.error(
            "%d track_locations collision chain(s) were NOT collapsed: rows joined "
            "only through one another, whose survivors depend on the order the hub "
            "received them. Compare with the hub's rows and delete the ones it does "
            "not hold. Example location ids: %s",
            len(chains),
            [member.location_id for member in chains[0]],
        )
    if not normalize_locations.scan(conn):
        return 0
    collapses = normalize_locations.collapse_all(conn)
    twins = [collapse for collapse in collapses if collapse.losers]
    log.warning(
        "collapsed %d track_locations NFC twin group(s) before the offer, "
        "dropping %d loser row(s) that lost last-writer-wins to their twin, "
        "and rewrote %d lone non-NFC location(s) in place: %s",
        len(twins),
        sum(len(collapse.losers) for collapse in twins),
        len(collapses) - len(twins),
        [collapse.describe() for collapse in collapses[:5]],
    )
    return len(twins)


# ----- stale persisted identity remaps -----------------------------------------


def stale_identity_remaps(
    channel: HubTransport, conn: sqlite3.Connection, machine_id: str
) -> list[tuple[str, str]]:
    """Persisted ``(loser, survivor)`` pairs the hub serves as TWO live tracks.

    Evidence, not inference: the hub's ``GET /rows`` lists only rows in its
    own sync set, so a pair appearing there in full is two tracks the hub
    counts as independent -- neither collapsed nor held by its own identity
    election. Both halves are required: a live loser beside an ABSENT
    survivor is the hub holding the opposite verdict, which the reversed
    remap repair in ``apply_hub_identity_rejects`` already settles. The
    survivor half is the pair's own OR the one its chain ends at, since a
    chain ``A -> B -> C`` moves A's rows to C even while the hub lacks B
    (:func:`_survivor_reach`). A spoke with no persisted remap asks nothing.
    Sorted for a stable log.
    """
    persisted = load_identity_remap(conn)
    if not persisted:
        return []
    hub_tracks = digest_diff.fetch_hub_rows(channel, machine_id, "tracks")
    return _both_halves_live(conn, persisted, hub_tracks)


def _both_halves_live(
    conn: sqlite3.Connection,
    persisted: Mapping[str, str],
    hub_tracks: Mapping[tuple[str, ...], Any],
) -> list[tuple[str, str]]:
    live = {pk[0] for pk in hub_tracks}
    reach = _survivor_reach(conn)
    return sorted(
        (loser, survivor)
        for loser, survivor in persisted.items()
        if loser in live and reach[loser] & live
    )


def stale_remaps_the_offer_would_spread(
    channel: HubTransport,
    conn: sqlite3.Connection,
    machine_id: str,
    rows: list[RowChange],
) -> list[tuple[str, str]]:
    """Stale remaps whose survivor THIS offer names, checked before it is pushed.

    A persisted remap moves the loser's children onto the survivor, and a
    moved row keeps any pending changelog entry, so a push offers it keyed to
    the survivor. When the hub contradicts that remap those rows belong to
    the loser: pushing them re-keys the loser's data on the hub, where no
    recovery can tell them from the survivor's own. ``rows`` is the exact
    offer about to be pushed, so nothing logged later escapes the check. A
    chain ``A -> B -> C`` moves A's rows to C, so a pair matches when the
    offer names its survivor OR the survivor its chain ends at. The hub is
    asked only when the offer names one of those outside ``tracks``, so an
    ordinary round sends no request.
    """
    reach = _survivor_reach(conn)
    named = _ids_named_by(rows)
    if not any(survivors & named for survivors in reach.values()):
        return []
    stale = stale_identity_remaps(channel, conn, machine_id)
    return [pair for pair in stale if reach[pair[0]] & named]


def remap_pairs_the_offer_relies_on(
    conn: sqlite3.Connection, rows: list[RowChange]
) -> list[tuple[str, str]]:
    """Claims keyed to the actual survivor or chain terminal named by this offer."""
    named = _ids_named_by(rows)
    return sorted(
        (loser, target)
        for loser, reach in _survivor_reach(conn).items()
        for target in reach & named
    )


def _survivor_reach(conn: sqlite3.Connection) -> dict[str, set[str]]:
    """Each persisted loser -> its persisted survivor and its chain's terminal one.

    The terminal is what
    :func:`apps.sync_hub.engine_identity_map.prepare_spoke_identity` moves children to
    (:func:`effective_identity_remap`); both can key a moved row.
    """
    effective = effective_identity_remap(conn)
    return {
        loser: {survivor, effective.get(loser, survivor)}
        for loser, survivor in load_identity_remap(conn).items()
    }


def _ids_named_by(rows: list[RowChange]) -> set[str]:
    """Track ids a child row or a playlist's membership bundle points at."""
    named: set[str] = set()
    for row in rows:
        if row.table == "tracks":
            continue
        named.add(str(row.values.get("stable_id")))
        named.update(str(member.get("stable_id")) for member in row.members or ())
    return named


def retire_stale_remaps(
    channel: HubTransport,
    conn: sqlite3.Connection,
    machine_id: str,
    hub_machine_id: str,
    digests: tuple[SyncDigest, SyncDigest] | None,
) -> list[tuple[str, str]]:
    """Retire the stale remaps, ONLY if they explain every divergent row.

    ``digests`` is the settle's (local, hub) pair that disagreed; ``None``
    (a halt that compared nothing) and no divergent table both return
    ``[]``. Every hub read happens first: the sync-eligible rows of
    ``tracks`` and of each divergent table (``GET /rows``), and the losers'
    identity-repair bundle (``GET /pull`` with ``bundle_stable_ids``, which
    moves no cursor). A closing ``GET /digest`` must then show the hub where
    the settle compared it (:func:`_hub_moved_since`), so every read saw
    one hub state. Then ONE ``BEGIN IMMEDIATE`` transaction proves and
    repairs together (:func:`_retire_if_every_row_is_theirs`), so no local
    write can land between the proof and the change, and a crash rolls it
    all back: no moment exists with the remap gone and a moved row left.

    Anything unproven changes nothing. A second settled cause returns ``[]``
    so the caller's original ``SyncDigestMismatch`` stands. A hub or local
    write that landed during the proof raises :class:`RecoveryProofMoved`
    so the scheduler retries instead of halting. That includes a copy the
    old remap made under a new key, which the bundle cannot take back, as
    a second cause (not a moved proof).
    """
    persisted = load_identity_remap(conn)
    if digests is None or not persisted:
        return []
    measured, hub_digest = digests
    divergent = measured.divergent_tables(hub_digest)
    if not divergent:
        return []
    hub_rows: HubRows = {"tracks": digest_diff.fetch_hub_rows(channel, machine_id, "tracks")}
    stale = _both_halves_live(conn, persisted, hub_rows["tracks"])
    if not stale:
        return []
    hub_rows.update(_hub_rows_of(channel, machine_id, divergent, skip=hub_rows.keys()))
    try:
        bundle = _loser_bundles(channel, machine_id, [loser for loser, _ in stale])
    except _BundleChunksDisagree as disagree:
        return _keep_stale_remaps(stale, _Refusal(str(disagree), moved=True))
    refusal = _hub_moved_since(channel, machine_id, hub_digest)
    if refusal is None:
        evidence = _Evidence(persisted, measured, divergent, stale, hub_rows, bundle)
        refusal = _retire_if_every_row_is_theirs(conn, hub_machine_id, evidence)
    if refusal is not None:
        return _keep_stale_remaps(stale, refusal)
    log.warning(
        "retired %d persisted identity remap(s) the hub contradicts: it serves "
        "each loser and its survivor as two independent live tracks (ADR-0074 "
        "hub identity authority). Every divergent row was theirs; applied the "
        "losers' %d hub bundle row(s) so they and their children stand under "
        "their own ids: %s",
        len(stale),
        len(bundle["rows"]),
        stale,
    )
    return stale


def _hub_rows_of(
    channel: HubTransport, machine_id: str, tables: Sequence[str], *, skip: Collection[str]
) -> HubRows:
    """The hub's sync-eligible rows of each table not already in ``skip``."""
    return {
        table: digest_diff.fetch_hub_rows(channel, machine_id, table)
        for table in tables
        if table not in skip
    }


def _hub_moved_since(
    channel: HubTransport, machine_id: str, compared: SyncDigest
) -> _Refusal | None:
    """Why the hub reads may span two hub states, or ``None``.

    A spoke cannot lock the hub, so the reads are bracketed instead
    (optimistic concurrency): the settle's hub digest before them, and this
    second one after the last. An unchanged changelog ``seq`` means the hub
    accepted no write in between; an unchanged ``overall`` means no other
    path moved its content either. A moved hub is proven again next sync.
    """
    now = _fetch_hub_digest(channel, machine_id)
    if (now.seq, now.overall) == (compared.seq, compared.overall):
        return None
    return _Refusal(
        f"the hub moved during the proof (seq {compared.seq} -> {now.seq})", moved=True
    )


def _retire_if_every_row_is_theirs(
    conn: sqlite3.Connection, hub_machine_id: str, evidence: _Evidence
) -> _Refusal | None:
    """Under ONE write lock: re-prove everything, then retire and repair.

    Returns why it refused, having written nothing, or ``None`` once the
    remaps are deleted and the bundle applied with the pull's own merge in
    the same transaction (:func:`_why_the_proof_fails` is the proof).
    """
    with _transaction(conn, immediate=True):
        refusal = _why_the_proof_fails(conn, evidence)
        if refusal is not None:
            return refusal
        remap = load_identity_remap(conn)
        for loser, _survivor in evidence.stale:
            _remove_remap_loser(conn, remap, loser)
        engine.merge_machines(
            conn, _machines_from(evidence.bundle, "pull"), caller_id=hub_machine_id
        )
        engine.spoke_apply(conn, _rows_from(evidence.bundle, "pull"))
    return None


def _why_the_proof_fails(conn: sqlite3.Connection, evidence: _Evidence) -> _Refusal | None:
    """Re-check, under the caller's write lock, everything the proof assumed.

    In order: the whole persisted remap map is unchanged (survivor reach and
    attribution follow its chains); the local digest still equals the
    settle's, so no sync-eligible row in ANY table moved since it was
    compared; no bundle row would replace a local row on an exact stamp tie
    with other bytes, except the remap's own in-place move (this reaches the
    rows the digest holds out, such as a loser this spoke still stores); and
    every divergent row is the remaps' doing.
    """
    if load_identity_remap(conn) != evidence.persisted:
        return _Refusal("the persisted remaps changed after the proof began", moved=True)
    now = sync_digest(conn)
    if now.overall != evidence.measured.overall:
        moved = list(now.divergent_tables(evidence.measured))
        return _Refusal(f"the local state moved in {moved} after the settle measured it", moved=True)
    losers_of = _losers_by_survivor(conn, evidence.stale)
    clobbered = _tied_rows_the_bundle_would_replace(
        conn, _rows_from(evidence.bundle, "pull"), losers_of
    )
    if clobbered:
        examples = [digest_diff.format_pk(table, pk) for table, pk in clobbered[:5]]
        return _Refusal(
            f"the bundle would replace {len(clobbered)} local row(s) at the same "
            f"stamp with other bytes, a change that was never stamped: {examples}",
            moved=False,
        )
    owned = _hub_rows_owned_by(evidence.bundle, {loser for loser, _ in evidence.stale})
    claims = _claimed_loser_rows(conn, evidence.divergent, losers_of, evidence.hub_rows)
    unexplained = [row for row, claim in claims if claim not in owned]
    return _Refusal(_describe_unexplained(unexplained), moved=False) if unexplained else None


def _tied_rows_the_bundle_would_replace(
    conn: sqlite3.Connection, rows: list[RowChange], losers_of: Mapping[str, list[str]]
) -> list[RowKey]:
    """Bundle rows whose apply would replace other local bytes on an exact tie.

    The pull merge gives the hub an exact ``(updated_at, origin)`` tie, which
    only loses a local change that was never stamped. The one tie it is
    meant to win is the remap's own in-place move. Compared on the columns
    both sides carry, so a schema newer on one side cannot fake a change.
    A tied playlist's members need no check here. A member naming a stored
    loser holds its whole playlist out of the digest; the hub never offers a
    held playlist, so its copy then diverges and no loser owns it, and a hold
    begun after the settle moves the digest instead.
    """
    clobbered: list[RowKey] = []
    for row in rows:
        local = _local_canonical_row(conn, row.table, row.pk)
        if local is None or lww_key(local, table=row.table) != lww_key(row.values, table=row.table):
            continue
        shared = local.keys() & row.values.keys()
        mine = agreement_values(row.table, {column: local[column] for column in shared})
        theirs = agreement_values(row.table, {column: row.values[column] for column in shared})
        if mine != theirs and not _is_an_in_place_move(mine, theirs, losers_of):
            clobbered.append((row.table, row.pk))
    return clobbered


def _local_canonical_row(
    conn: sqlite3.Connection, table: str, pk: tuple[str, ...]
) -> dict[str, Any] | None:
    """The stored row at ``pk``, sync-eligible or held out, as the digest sees it."""
    columns = table_columns(conn, table)
    where = " AND ".join(f"{column} = ?" for column in pk_columns(table))
    row = conn.execute(f"SELECT {', '.join(columns)} FROM {table} WHERE {where}", pk).fetchone()
    return None if row is None else canonical_row(table, columns, row)


def _is_an_in_place_move(
    local: Mapping[str, Any], hub: Mapping[str, Any], losers_of: Mapping[str, list[str]]
) -> bool:
    """Whether ``local`` is ``hub`` with only ``stable_id`` moved to a survivor."""
    survivor = local.get("stable_id")
    if not isinstance(survivor, str):
        return False
    return any({**local, "stable_id": loser} == hub for loser in losers_of.get(survivor, ()))


def _describe_unexplained(unexplained: list[RowKey]) -> str:
    tables = sorted({table for table, _pk in unexplained})
    examples = [digest_diff.format_pk(table, pk) for table, pk in unexplained[:5]]
    return (
        f"{len(unexplained)} divergent row(s) in {tables} are not the remaps' "
        f"doing. Examples: {examples}"
    )


def bundle_stable_id_chunks(losers: Sequence[str]) -> tuple[tuple[str, ...], ...]:
    """Loser ids grouped so each ``GET /pull`` stays under a proxy header budget."""
    ordered = tuple(sorted(losers))
    size = BUNDLE_STABLE_IDS_PER_GET
    return tuple(ordered[index : index + size] for index in range(0, len(ordered), size))


def _keep_stale_remaps(stale: Sequence[tuple[str, str]], refusal: _Refusal) -> list[tuple[str, str]]:
    """Log the kept remaps, then retry a moved proof or let a settled one stand."""
    _log_kept_stale_remaps(stale, refusal)
    if refusal.moved:
        raise RecoveryProofMoved(refusal.reason)
    return []


def _log_kept_stale_remaps(stale: Sequence[tuple[str, str]], refusal: _Refusal) -> None:
    """WARNING, refusal first, sampled pairs: ERROR used to flood Sentry.

    The closing advice follows ``moved``, as the caller does: only a move
    is retried, and a settled refusal halts until someone looks.
    """
    advice = (
        "a later quiet sync retries the proof"
        if refusal.moved
        else "nothing moved, so sync halts here until the divergence is investigated"
    )
    log.warning(
        "%s The original outcome stands; %s.",
        kept_stale_remap_message(stale, refusal.reason),
        advice,
    )


def _loser_bundles(
    channel: HubTransport, machine_id: str, losers: Sequence[str]
) -> Mapping[str, Any]:
    """The hub's identity-repair bundle for ``losers``: rows plus machines.

    Chunked: one GET with every loser overflows reverse-proxy header limits
    on a library-scale remap set (OPEN-DJ-BE-91, 161 pairs).
    """
    rows: list[Any] = []
    machines: list[Any] = []
    seen: set[str] = set()
    # Losers in two chunks can share a playlist, and each response carries
    # that playlist's whole membership: keep one copy, not one per chunk.
    # Only an identical copy is dropped; a different one means the hub
    # answered two chunks from two states, and no bundle can stand on that.
    seen_rows: dict[tuple[str, str], Any] = {}
    for chunk in bundle_stable_id_chunks(losers):
        payload = channel.get(
            f"{API_PREFIX}/pull",
            {
                "machine_id": machine_id,
                "bundle_stable_ids": list(chunk),
                "capabilities": capabilities.QUARANTINE_V1,
            },
        )
        for row in _wire_list(payload, "rows"):
            key = _wire_row_key(row)
            if key is not None:
                if key in seen_rows:
                    if seen_rows[key] != row:
                        raise _BundleChunksDisagree(
                            f"pull chunks disagree on {key[0]} {key[1]}: the hub moved "
                            "between bundle reads"
                        )
                    continue
                seen_rows[key] = row
            rows.append(row)
        for machine in _wire_list(payload, "machines"):
            machine_id_of = (
                machine.get("machine_id") if isinstance(machine, Mapping) else None
            )
            if isinstance(machine_id_of, str):
                if machine_id_of in seen:
                    continue
                seen.add(machine_id_of)
            machines.append(machine)
    return {"rows": rows, "machines": machines}


def _wire_row_key(row: Any) -> tuple[str, str] | None:
    """``(table, pk)`` of a wire row, or None for a malformed one parsing rejects later.

    The pk is keyed as the JSON the hub sent, not stringified, so ``1`` and
    ``"1"`` never collapse into one row here.
    """
    if not isinstance(row, Mapping):
        return None
    table, pk = row.get("table"), row.get("pk")
    if not isinstance(table, str) or not isinstance(pk, list):
        return None
    return table, json.dumps(pk)


def _wire_list(payload: Mapping[str, Any], key: str) -> list[Any]:
    raw = payload.get(key)
    if not isinstance(raw, list):
        raise SyncTransportError(f"pull response lacks a {key!r} array")
    return raw


def _hub_rows_owned_by(bundle: Mapping[str, Any], losers: Collection[str]) -> set[RowKey]:
    """Every bundle row keyed to a loser: its ``tracks`` row, children, memberships.

    A playlist row in the bundle only carries the membership list; the
    playlist itself is not the loser's.
    """
    membership_pk = pk_columns(MEMBERSHIP_TABLE)
    owned: set[RowKey] = set()
    for row in _rows_from(bundle, "pull"):
        if row.table != "playlists":
            owned.add((row.table, row.pk))
            continue
        owned.update(
            (MEMBERSHIP_TABLE, tuple(str(member[column]) for column in membership_pk))
            for member in row.members or ()
            if member.get("stable_id") in losers
        )
    return owned


def _claimed_loser_rows(
    conn: sqlite3.Connection,
    divergent: Sequence[str],
    losers_of: Mapping[str, list[str]],
    hub_rows: HubRows,
) -> list[tuple[RowKey, RowKey | None]]:
    """Every divergent row, paired with the loser hub row it would have to be.

    A hub-only row claims itself. A local row claims its own pk when it
    reproduces the hub row there once ``stable_id`` is put back from the
    survivor to a loser (a remap rewrites such a row in place), else
    ``None``. The survivor may be the pair's own or its chain's terminal
    (:func:`_survivor_reach`).
    """
    claims: list[tuple[RowKey, RowKey | None]] = []
    for table in divergent:
        by_pk = hub_rows[table]
        local_pks: set[tuple[str, ...]] = set()
        for pk, local_hex, canonical in digest_diff.iter_eligible_local_rows(conn, table):
            local_pks.add(pk)
            hub_row = by_pk.get(pk)
            if hub_row is not None and hub_row.canonical_hex == local_hex:
                continue
            moved = hub_row is not None and _moved_from_a_loser(table, canonical, hub_row, losers_of)
            claims.append(((table, pk), (table, pk) if moved else None))
        claims.extend(((table, pk), (table, pk)) for pk in by_pk if pk not in local_pks)
    return claims


def _losers_by_survivor(
    conn: sqlite3.Connection, stale: list[tuple[str, str]]
) -> dict[str, list[str]]:
    """Survivor (own or chain terminal) -> the stale losers whose rows it may hold."""
    reach = _survivor_reach(conn)
    losers_of: dict[str, list[str]] = {}
    for loser, _survivor in stale:
        for survivor in reach[loser]:
            losers_of.setdefault(survivor, []).append(loser)
    return losers_of


def _moved_from_a_loser(
    table: str,
    canonical: Mapping[str, Any],
    hub_row: digest_diff.HubRowSample,
    losers_of: Mapping[str, list[str]],
) -> bool:
    """Whether this local row is the hub row at its pk, byte for byte, once
    ``stable_id`` is put back to one of its survivor's losers. A table with
    no ``stable_id`` column holds no moved rows."""
    survivor = canonical.get("stable_id")
    if not isinstance(survivor, str):
        return False
    return any(
        hub_row.canonical_hex == digest_diff.canonical_hex({**canonical, "stable_id": loser}, table=table)
        for loser in losers_of.get(survivor, ())
    )


__all__ = [
    "BUNDLE_STABLE_IDS_PER_GET",
    "RecoveryProofMoved",
    "bundle_stable_id_chunks",
    "collapse_location_twins",
    "retire_stale_remaps",
    "stale_identity_remaps",
    "stale_remaps_the_offer_would_spread",
]
