"""OpenDJ playlist membership integrity after duplicate merge (LIBM-77).

Not in ``contract/``: it reads state.db through a ``sqlite3.Connection``, which is not a
boundary type. Delivery code reaches the verifier through ``apps.dedup.http``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path


class MergeMembershipIntegrityError(RuntimeError):
    """A playlist membership still names a removed duplicate or a missing track."""


def orphan_playlist_membership_stable_ids(
    conn: sqlite3.Connection,
    *,
    removed_stable_ids: frozenset[str] = frozenset(),
) -> list[str]:
    """Stable ids in live memberships that dangle or still name removed duplicates."""
    dangling = [
        str(row[0])
        for row in conn.execute(
            """
            SELECT DISTINCT m.stable_id
              FROM playlist_memberships m
              LEFT JOIN tracks t
                ON t.stable_id = m.stable_id AND t.deleted_at IS NULL
             WHERE m.deleted_at IS NULL
               AND t.stable_id IS NULL
            """
        ).fetchall()
    ]
    still_alias: list[str] = []
    if removed_stable_ids:
        placeholders = ",".join("?" for _ in removed_stable_ids)
        still_alias = [
            str(row[0])
            for row in conn.execute(
                f"""
                SELECT DISTINCT m.stable_id
                  FROM playlist_memberships m
                 WHERE m.deleted_at IS NULL
                   AND m.stable_id IN ({placeholders})
                """,
                tuple(sorted(removed_stable_ids)),
            ).fetchall()
        ]
    return sorted({*dangling, *still_alias})


def verify_opendj_merge_membership_integrity(
    state_db: Path,
    *,
    removed_stable_ids: frozenset[str],
) -> None:
    """Fail closed when merge left alias ids or dangling memberships in state.db."""
    if not state_db.is_file():
        raise FileNotFoundError(f"state DB missing: {state_db}")
    conn = sqlite3.connect(state_db)
    try:
        bad = orphan_playlist_membership_stable_ids(conn, removed_stable_ids=removed_stable_ids)
    finally:
        conn.close()
    if bad:
        joined = ", ".join(bad)
        raise MergeMembershipIntegrityError(f"playlist memberships still reference removed or missing tracks: {joined}")
