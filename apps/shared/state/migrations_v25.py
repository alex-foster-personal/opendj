"""Migration 24 -> 25: transition memory (MEMORY-01, ADR-0129).

``pair_transitions`` holds one saved transition per ordered pair of tracks: the plan that last ran between them, or
the one a person mixed by hand, as the plan document ``apps/autodj/plan.py`` parses. Most recent wins, so a retry that
sounds better replaces the plan it improved on.

Machine-local for now: it adds no write-token trigger and no wire change. Ids are stable ids, so syncing it later is
additive.
"""
from __future__ import annotations

import sqlite3

PAIR_TRANSITION_SOURCES: tuple[str, ...] = ("planner", "captured", "edited")

_V25: list[str] = [
    """
    CREATE TABLE pair_transitions (
        out_track_id TEXT NOT NULL,
        in_track_id TEXT NOT NULL,
        plan_json TEXT NOT NULL,
        source TEXT NOT NULL CHECK (source IN ('planner', 'captured', 'edited')),
        style TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        times_played INTEGER NOT NULL DEFAULT 0 CHECK (times_played >= 0),
        PRIMARY KEY (out_track_id, in_track_id)
    )
    """,
]


def repair_pair_transitions_if_missing(conn: sqlite3.Connection, *, stamped_version: int) -> None:
    """Create ``pair_transitions`` when ``schema_meta`` is v25+ but the table is absent.

    The reverted #7886 build stamped v25 after library-organization DDL without
    transition memory (issue #7961). v26 recreates the table on upgrade, but a
    database already stamped at :data:`apps.shared.state.schema.SCHEMA_VERSION`
    never re-enters the ladder, so :func:`apps.shared.state.schema.apply_migrations`
    calls this after the version loop.
    """
    if stamped_version < 25:
        return
    present = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pair_transitions'"
    ).fetchone()
    if present is not None:
        return
    for statement in _V25:
        conn.execute(statement.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1))


__all__ = ["PAIR_TRANSITION_SOURCES", "_V25", "repair_pair_transitions_if_missing"]
