"""Re-queue legacy unlogged rows only after proving their absence on the hub."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Sequence

from apps.shared.state import sync_stamp
from apps.sync_hub import client_recovery, digest_diff, protocol, sync_set
from apps.sync_hub.client_transport_ops import _transaction
from apps.sync_hub.transport import HubTransport, SyncTransportError

log = logging.getLogger("apps.sync_hub.client")
RowKey = tuple[str, tuple[str, ...]]


def _unlogged(conn: sqlite3.Connection, table: str, pk: tuple[str, ...]) -> bool:
    # Uses idx_local_changelog_table, including history below the push fence.
    return (
        conn.execute(
            "SELECT 1 FROM local_changelog WHERE table_name = ? AND row_pk = ? LIMIT 1",
            (table, protocol.encode_row_pk(pk)),
        ).fetchone()
        is None
    )


def _candidates(conn: sqlite3.Connection, tables: Sequence[str]) -> dict[RowKey, str]:
    return {
        (table, pk): row_hex
        for table in tables
        for pk, row_hex, _canonical in digest_diff.iter_eligible_local_rows(conn, table)
        if _unlogged(conn, table, pk)
    }


def requeue_missing(
    channel: HubTransport,
    conn: sqlite3.Connection,
    machine_id: str,
    digests: tuple[protocol.SyncDigest, protocol.SyncDigest] | None,
) -> int:
    """One bounded proof; never rewrites a domain row or holds a lock over I/O.

    Only conclusive divergent tables are scanned. All candidates, rather than
    the diagnostic sample, are compared with complete strict hub inventories.
    A moved proof writes nothing and is retried by the caller on the next sync.
    """
    if digests is None:
        return 0
    measured, remote = digests
    if measured.quarantined is None or remote.quarantined is None:
        return 0  # An older peer did not prove that this comparison is conclusive.
    excluded = measured.inconclusive_tables(remote)
    tables = [table for table in measured.divergent_tables(remote) if table not in excluded]
    missing = _missing_candidates(channel, conn, machine_id, tables)
    if missing is None:
        return 0
    refusal = client_recovery._hub_moved_since(channel, machine_id, remote)
    if refusal is not None:
        raise client_recovery.RecoveryProofMoved(refusal.reason)
    if not missing:
        return 0
    return _queue_missing(conn, machine_id, measured, tables, missing)


def _missing_candidates(
    channel: HubTransport,
    conn: sqlite3.Connection,
    machine_id: str,
    tables: Sequence[str],
) -> dict[RowKey, str] | None:
    """Read local candidates without a write lock, then all relevant hub pages."""
    with _transaction(conn):
        candidates = _candidates(conn, tables)
    if not candidates:
        return None
    inventories = {
        table: _hub_inventory(channel, conn, machine_id, table)
        for table in sorted({table for table, _pk in candidates})
    }
    return {key: value for key, value in candidates.items() if key[1] not in inventories[key[0]]}


def _queue_missing(
    conn: sqlite3.Connection,
    machine_id: str,
    measured: protocol.SyncDigest,
    tables: Sequence[str],
    missing: dict[RowKey, str],
) -> int:
    """Revalidate the measured snapshot and queue once per offer under one lock."""
    with _transaction(conn, immediate=True):
        if protocol.sync_digest(conn).overall != measured.overall:
            raise client_recovery.RecoveryProofMoved("local state moved during unlogged-row proof")
        current = _candidates(conn, tables)
        if any(current.get(key) != value for key, value in missing.items()):
            raise client_recovery.RecoveryProofMoved("unlogged candidates changed during proof")
        offers = _offer_keys(conn, missing)
        for table, pk in sorted(offers):
            # Bookkeeping only: deliberately do NOT store the returned stamp.
            sync_stamp.stamp_and_log(conn, table, pk, machine_id)
    if offers:
        log.warning(
            "re-queued %d offer key(s) for unlogged rows proven absent on hub; domain stamps unchanged; sample: %s",
            len(offers),
            [digest_diff.format_pk(table, pk) for table, pk in sorted(offers)[:10]],
        )
    return len(offers)


def _offer_keys(conn: sqlite3.Connection, missing: dict[RowKey, str]) -> set[RowKey]:
    """Memberships travel only in their eligible owning playlist's bundle."""
    offers = {key for key in missing if key[0] != protocol.MEMBERSHIP_TABLE}
    parents = {pk[0] for table, pk in missing if table == protocol.MEMBERSHIP_TABLE}
    if parents:
        offers.update(
            ("playlists", pk)
            for pk, _hex, _canonical in digest_diff.iter_eligible_local_rows(conn, "playlists")
            if pk[0] in parents
        )
    return offers


def _hub_inventory(
    channel: HubTransport,
    conn: sqlite3.Connection,
    machine_id: str,
    table: str,
) -> dict[tuple[str, ...], digest_diff.HubRowSample]:
    """Validate global ordering with the schema's native integer key types."""
    rows = digest_diff.fetch_hub_rows(channel, machine_id, table, strict=True)
    # Use the same table specification and coercion as the server's cursor walk.
    pk_columns = sync_set.spec_for(table).pk
    types = digest_diff._pk_column_types(conn, table, pk_columns)
    previous = None
    for pk in rows:
        try:
            bound = tuple(
                digest_diff._coerce_pk_bind(value, types[column]) for column, value in zip(pk_columns, pk, strict=True)
            )
        except ValueError as exc:
            raise SyncTransportError(f"invalid recovery inventory integer key for {table}") from exc
        if tuple(str(value) for value in bound) != pk or (previous is not None and bound <= previous):
            raise SyncTransportError(f"recovery inventory keys for {table} did not progress canonically")
        previous = bound
    return rows
