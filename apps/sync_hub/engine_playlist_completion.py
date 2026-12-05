"""Recognize an omitted part of an otherwise identical playlist bundle."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import Any

from apps.sync_hub import protocol


def completes_stored_bundle(conn: sqlite3.Connection, change: protocol.RowChange) -> bool:
    """Permit only strict bundle completion, never replacement of a stored value.

    Legacy membership writes sometimes omitted both the queue entry and the
    parent's stamp. An equal parent alone cannot license replacing its list.
    The complete incoming bundle must contain every stored member unchanged,
    plus at least one missing member. Conflicting parents, positions, members,
    removals and ordinary identical retries retain the normal LWW refusal.
    This runs after the stored-stamp and membership-quarantine checks.
    """
    if change.table != "playlists" or not change.members:
        return False
    columns = protocol.table_columns(conn, "playlists")
    stored = conn.execute(f"SELECT {', '.join(columns)} FROM playlists WHERE playlist_id = ?", change.pk).fetchone()
    if stored is None or tuple(stored) != tuple(change.values.get(column) for column in columns):
        return False
    columns = protocol.table_columns(conn, protocol.MEMBERSHIP_TABLE)
    incoming = _incoming_members(change.pk[0], change.members, columns)
    existing = {
        tuple(row)
        for row in conn.execute(
            f"SELECT {', '.join(columns)} FROM {protocol.MEMBERSHIP_TABLE} WHERE playlist_id = ?",
            change.pk,
        )
    }
    return incoming is not None and existing < incoming


def _incoming_members(
    playlist_id: str, members: Sequence[dict[str, Any]], columns: Sequence[str]
) -> set[tuple[Any, ...]] | None:
    """Validate the complete member list, including unique compound keys."""
    expected = set(columns)
    incoming: set[tuple[Any, ...]] = set()
    keys: set[tuple[Any, ...]] = set()
    for member in members:
        if set(member) != expected or str(member["playlist_id"]) != playlist_id:
            return None
        key = tuple(member[column] for column in protocol.MEMBERSHIP_SPEC.pk)
        if key in keys:
            return None
        keys.add(key)
        incoming.add(tuple(member[column] for column in columns))
    return incoming
