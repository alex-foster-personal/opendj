"""Pure OpenDJ playlist membership rewrite helpers for duplicate merge.

The route owns PlaylistStore I/O, CAS, and the apply journal. This module only
rewrites stable-id lists and selects which playlists mention an alias.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from .inbox_playlist import INBOX_PLAYLIST_ID

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True, slots=True)
class StableIdReference:
    """One state.db table column that must not keep naming a merged-away alias."""

    table: str
    column: str
    live_predicate: str | None = None


# Duplicate merge (LIBM-76) rewrites OpenDJ playlist membership only; each entry
# is probed after apply so a partial rewrite fails closed in tests.
SUPPORTED_STABLE_ID_REFERENCES: tuple[StableIdReference, ...] = (
    StableIdReference(
        table="playlist_memberships",
        column="stable_id",
        live_predicate="deleted_at IS NULL",
    ),
)


def _ident(name: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"unsupported SQL identifier: {name!r}")
    return name


def reference_counts(
    conn: sqlite3.Connection,
    stable_id: str,
    *,
    references: tuple[StableIdReference, ...] = SUPPORTED_STABLE_ID_REFERENCES,
) -> dict[str, int]:
    """Return live reference counts per supported table for one stable_id."""
    counts: dict[str, int] = {}
    for ref in references:
        table = _ident(ref.table)
        column = _ident(ref.column)
        predicate = f" AND ({ref.live_predicate})" if ref.live_predicate else ""
        row = conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE {column} = ?{predicate}",
            (stable_id,),
        ).fetchone()
        counts[ref.table] = int(row[0] if row is not None else 0)
    return counts


def dangling_loser_references(
    conn: sqlite3.Connection,
    loser: str,
    *,
    references: tuple[StableIdReference, ...] = SUPPORTED_STABLE_ID_REFERENCES,
) -> dict[str, int]:
    """Supported tables that still reference the losing stable id after merge."""
    counts = reference_counts(conn, loser, references=references)
    return {table: count for table, count in counts.items() if count > 0}


def rewrite_items(
    items: Sequence[str],
    alias_ids: set[str],
    survivor: str,
) -> list[str]:
    """Replace every alias position with the survivor; keep duplicate slots."""
    return [survivor if stable_id in alias_ids else stable_id for stable_id in items]


def playlists_to_rewrite(
    playlists: Iterable[Any],
    alias_ids: set[str],
) -> list[Any]:
    """Playlists whose membership contains at least one alias stable id."""
    return [
        playlist
        for playlist in playlists
        if playlist.playlist_id != INBOX_PLAYLIST_ID
        and any(stable_id in alias_ids for stable_id in playlist.items)
    ]
