"""Which STORED rows are in this machine's sync set, and which are held back.

Round 5. One definition, read by both the offer
(:mod:`apps.sync_hub.engine_changes`) and the digest
(:mod:`apps.sync_hub.protocol`), because they must exclude the SAME rows. A
digest that hashes a row the push cannot offer makes two converged peers
disagree forever, which fires the ADR 04 c6 corruption alarm on ordinary
legacy data -- the brick this round removed, wearing a different hat.

A row is held back for one of these reasons, and the FK cascade is why this
module exists rather than a one-line stamp predicate:

1. **Its own stored stamp cannot be ordered.** See
   :mod:`apps.shared.state.sync_stamp` rule 4. Stamp repair
   (``python -m apps.shared.state.normalize_stamps --live``) clears only
   this class.
2. **Identity-dup:** two identified tracks share a content identity; the
   LWW loser (and its children) stay local. The survivor is offered
   instead.
3. **Identity-hold:** an inferred-tier track with no content_hash and no
   normalizable ISRC. :func:`remedy_for` still names
   ``backfill_content_hash --live`` or ``/fix-links`` for that mapping;
   ADR-0068 now offers most of those rows as ``hash_pending``.
4. **A row it REFERENCES is held back** (parent-held / membership-held),
   or the parent is missing, or the hub already settled the identity.
   Offering a child whose parent the peer does not have makes the peer
   answer the whole chunk with ``FOREIGN KEY constraint failed`` -- an
   HTTP 409 that re-fires on every retry forever, which is round 1
   finding 1's exact shape one table over. Observed live while this was
   being built::

       POST /api/v1/sync/push -> HTTP 409: track_vendor_ids: applying row
       ['0017e657...', 'rekordbox'] violates a constraint (FOREIGN KEY
       constraint failed)

So one held parent costs that parent AND its dependants. That is a bigger
blast radius than one row, and it is stated rather than hidden: the count
reports the total, every exclusion is logged with its cause, and
:func:`remedy_for` names the next step for that cause.

**Three walks, one accumulator that reads.** The transitive rule has to hold
in every walk that decides exclusions, and only one of them sees every row: a
FULL offer (and the digest) covers all of :data:`FK_ORDER` parents-first, but
a FENCED offer covers only the rows a changelog window names, and a hub PULL
covers one chunk of that window at a time. In those two the held parent is
routinely OUTSIDE the walk, so an accumulator that only remembers what the
walk showed it answers "free to go" for a parent it never looked at.
:class:`HeldKeys` therefore takes a connection and READS any parent the walk
has not judged, caching both verdicts. That is why it has one behavior rather
than a flag: a walk-scoped mode is the defect, and a mode nobody selects
cannot be selected wrongly.

The reason strings and FK graph live in :mod:`apps.sync_hub.sync_set_reasons`,
the identity election in :mod:`apps.sync_hub.sync_set_identity`, and the walk
(:class:`HeldKeys` and the per-row verdict) in :mod:`apps.sync_hub.sync_set_held`
(issue #9725); every name is re-exported here. This module keeps the operator
counts and the hold copy built on them.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from apps.sync_hub.protocol_common import (  # noqa: F401
    DELETED_AT,
    MEMBERSHIP_SPEC,
    MEMBERSHIP_TABLE,
    MODIFIED_AT,
    ORIGIN_DEVICE_ID,
    SPEC_BY_TABLE,
    SYNC_TABLES,
    TRACK_FIELDS_TABLE,
    UPDATED_AT,
    StampFault,
    SyncProtocolError,
    TableSpec,
    describe_faults,
    is_hash_pending_candidate,
    lww_key,
    stored_stamp_faults,
    table_columns,
)
from apps.sync_hub.sync_set_held import (  # noqa: F401
    HeldKeys,
    _stored_row_reason,
    _stored_row_verdict,
    _unsyncable_inferred_candidates,
    any_exclusion_root,
    any_identity_hold,
    any_orphan_child,
    any_stamp_fault,
    deciding_columns,
    excluded_counts,
    excluded_reason,
    membership_reason,
    row_reason,
    spec_for,
)
from apps.sync_hub.sync_set_identity import (  # noqa: F401
    IdentityKeys,
    IdentityRow,
    _add_identity_group_remaps,
    _invert_pk,
    _track_identity_reason,
    identity_duplicate_remap,
    identity_keys,
    identity_remap_from_rows,
    identity_row_select,
    is_hash_pending_track,
    library_has_identity_keys,
)
from apps.sync_hub.sync_set_reasons import (  # noqa: F401
    _MISSING_ROW,
    FK_ORDER,
    IDENTITY_DUP_REASON,
    IDENTITY_HOLD_REASON,
    IDENTITY_SETTLED_REASON,
    MEMBER_HELD_PREFIX,
    PARENT_HELD_SUFFIX,
    PARENT_KEYS,
    PARENT_MISSING_SUFFIX,
    SETTLED_PARENT_SUFFIX,
    ExclusionKind,
    exclusion_kind,
    hold_group,
    is_settled,
    remedy_for,
)


def iter_hash_pending_stable_ids(conn: sqlite3.Connection) -> Iterator[str]:
    """Stable ids of live rows that would travel with ``hash_pending: true``."""
    held = HeldKeys(conn)
    for stable_id, tier, content_hash, audio_hash, isrc in _unsyncable_inferred_candidates(conn):
        raw = {
            "stable_id": stable_id,
            "stable_id_tier": tier,
            "content_hash": content_hash,
            "audio_hash": audio_hash,
            "isrc": isrc,
        }
        if is_hash_pending_track(raw, held):
            yield str(stable_id)


def count_hash_pending(conn: sqlite3.Connection) -> int:
    """How many live tracks would travel with ``hash_pending: true``.

    Mirrors :func:`is_hash_pending_track` over live rows, excluding identity-dup
    losers. Cheap indexed-ish scan, no file I/O.
    """
    return sum(1 for _ in iter_hash_pending_stable_ids(conn))


def count_unsyncable_inferred(conn: sqlite3.Connection) -> int:
    """How many live tracks :func:`_track_identity_reason` would still hold.

    After ADR-0068 this is identity-dup losers only (hash_pending rows travel).
    """
    held = HeldKeys(conn)
    count = 0
    for stable_id, tier, content_hash, audio_hash, isrc in _unsyncable_inferred_candidates(conn):
        raw = {
            "stable_id": stable_id,
            "stable_id_tier": tier,
            "content_hash": content_hash,
            "audio_hash": audio_hash,
            "isrc": isrc,
        }
        reason = _track_identity_reason("tracks", raw, held)
        if reason == IDENTITY_DUP_REASON:
            count += 1
    return count


@dataclass(frozen=True)
class StampFaultRow:
    """One row held for a direct stamp fault, with every offending column."""

    table: str
    pk: tuple[str, ...]
    faults: tuple[StampFault, ...]


def stamp_fault_rows(conn: sqlite3.Connection) -> list[StampFaultRow]:
    """Every row with a direct stamp fault, for the normalizer bridge test."""
    if not any_stamp_fault(conn):
        return []
    rows: list[StampFaultRow] = []
    for table in FK_ORDER:
        spec = spec_for(table)
        columns = deciding_columns(conn, table)
        order_by = ", ".join(spec.pk)
        cursor = conn.execute(f"SELECT {', '.join(columns)} FROM {table} ORDER BY {order_by}")
        for row in cursor:
            faults = stored_stamp_faults(table, columns, row)
            if not faults:
                continue
            raw = dict(zip(columns, row, strict=True))
            pk = tuple(str(raw[column]) for column in spec.pk)
            rows.append(StampFaultRow(table=table, pk=pk, faults=faults))
    return rows


def exclusion_counts_by_kind(conn: sqlite3.Connection) -> dict[ExclusionKind, int]:
    """Rows outside the sync set, bucketed by :func:`exclusion_kind`."""
    if not any_exclusion_root(conn):
        return {}
    held = HeldKeys(conn)
    counts: dict[ExclusionKind, int] = {}
    for table in FK_ORDER:
        spec = spec_for(table)
        columns = deciding_columns(conn, table)
        order_by = ", ".join(spec.pk)
        cursor = conn.execute(f"SELECT {', '.join(columns)} FROM {table} ORDER BY {order_by}")
        for row in cursor:
            reason = excluded_reason(conn, table, columns, row, spec, held)
            if reason is None:
                continue
            kind = exclusion_kind(reason)
            counts[kind] = counts.get(kind, 0) + 1
    return counts


def count_quarantined_roots(conn: sqlite3.Connection) -> int:
    """Direct stamp faults, identity-dup holds and orphan children only (CSSTATUS-07)."""
    if not any_exclusion_root(conn):
        return 0
    held = HeldKeys(conn)
    count = 0
    for table in FK_ORDER:
        spec = spec_for(table)
        columns = deciding_columns(conn, table)
        order_by = ", ".join(spec.pk)
        cursor = conn.execute(f"SELECT {', '.join(columns)} FROM {table} ORDER BY {order_by}")
        for row in cursor:
            reason = row_reason(table, columns, row, spec, held)
            if reason is None:
                continue
            if exclusion_kind(reason) in ("stamp", "identity_dup", "parent_missing"):
                count += 1
    return count


def excluded_total(conn: sqlite3.Connection) -> int:
    """Every row this machine holds outside the sync set."""
    return sum(excluded_counts(conn).values())


_KIND_ORDER: tuple[ExclusionKind, ...] = (
    "stamp",
    "identity_dup",
    "identity_hold",
    "parent_held",
    "membership_held",
)


def _format_kind_counts(by_kind: Mapping[ExclusionKind, int]) -> str:
    parts = [
        f"{by_kind[kind]} {kind.replace('_', '-')}"
        for kind in _KIND_ORDER
        if by_kind.get(kind)
    ]
    return ", ".join(parts) if parts else "no root causes classified"


def format_hold_shortfall(
    conn: sqlite3.Connection,
    total: int,
    table_counts: Mapping[str, int] | None = None,
) -> str:
    """Per-cause hold copy for hub shortfall messages.

    Table counts are optional (digest has them; pull has a changelog-window
    total). Cause and remedy come from :func:`exclusion_counts_by_kind` and
    :func:`inconclusive_remedy` -- the same mapping operator logs use.
    """
    named = ""
    if table_counts:
        named = " (" + ", ".join(
            f"{table}={count}" for table, count in sorted(table_counts.items())
        ) + ")"
    breakdown = _format_kind_counts(exclusion_counts_by_kind(conn))
    remedy = inconclusive_remedy(conn, held_here=total)
    return f"{total} row(s) this hub holds{named}: {breakdown}. {remedy}"


def inconclusive_remedy(
    conn: sqlite3.Connection,
    *,
    held_here: int = 0,
    hub_quarantined: int | None = None,
) -> str:
    """Next-step line for inconclusive digest; normalize_stamps only when warranted."""
    if stamp_fault_rows(conn):
        return (
            "Run `python -m apps.shared.state.normalize_stamps --live` on this "
            "machine, then sync again."
        )
    if held_here == 0 and hub_quarantined:
        return (
            f"The hub holds {hub_quarantined} row(s) outside its sync set; "
            "repair them on the hub per hub engine-warn.log "
            "(``python -m apps.shared.state.normalize_stamps --live`` for "
            "stamp faults, ``python -m apps.shared.state.backfill_content_hash "
            "--live`` or ``/fix-links`` for identity holds, or resolve "
            "identity-duplicate losers), then sync again."
        )
    by_kind = exclusion_counts_by_kind(conn)
    if by_kind.get("identity_hold"):
        return (
            "Run `python -m apps.shared.state.backfill_content_hash --live` "
            "or `/fix-links` on machines holding identity-blocked tracks, "
            "then sync again."
        )
    if by_kind.get("identity_dup"):
        return (
            "Identity-duplicate losers are excluded locally; ensure both sides "
            "run the same build and sync again."
        )
    if by_kind.get("parent_held") or by_kind.get("membership_held"):
        return (
            "Transitive holds remain from a root exclusion; repair the root "
            "cause named in engine-warn.log, then sync again."
        )
    return "Repair exclusions named in engine-warn.log, then sync again."


def format_inconclusive_exclusion_summary(
    conn: sqlite3.Connection,
    held_here: int,
    held_hub: str | int,
    *,
    hub_quarantined: int | None = None,
) -> str:
    """Human-readable exclusion breakdown for inconclusive journal copy."""
    breakdown = _format_kind_counts(exclusion_counts_by_kind(conn))
    return (
        f"EXCLUDED rows on at least one side ({held_here} held here, "
        f"{held_hub} on the hub): {breakdown}. "
        f"{inconclusive_remedy(conn, held_here=held_here, hub_quarantined=hub_quarantined)}"
    )


__all__ = [
    "FK_ORDER",
    "IDENTITY_DUP_REASON",
    "IDENTITY_HOLD_REASON",
    "IDENTITY_SETTLED_REASON",
    "MEMBER_HELD_PREFIX",
    "PARENT_HELD_SUFFIX",
    "PARENT_KEYS",
    "PARENT_MISSING_SUFFIX",
    "SETTLED_PARENT_SUFFIX",
    "ExclusionKind",
    "HeldKeys",
    "IdentityKeys",
    "IdentityRow",
    "StampFaultRow",
    "any_exclusion_root",
    "any_identity_hold",
    "any_orphan_child",
    "any_stamp_fault",
    "count_hash_pending",
    "iter_hash_pending_stable_ids",
    "count_quarantined_roots",
    "count_unsyncable_inferred",
    "deciding_columns",
    "excluded_counts",
    "excluded_reason",
    "excluded_total",
    "exclusion_counts_by_kind",
    "exclusion_kind",
    "format_hold_shortfall",
    "format_inconclusive_exclusion_summary",
    "identity_duplicate_remap",
    "identity_keys",
    "identity_remap_from_rows",
    "identity_row_select",
    "library_has_identity_keys",
    "inconclusive_remedy",
    "is_hash_pending_track",
    "is_settled",
    "membership_reason",
    "remedy_for",
    "row_reason",
    "spec_for",
    "stamp_fault_rows",
]
