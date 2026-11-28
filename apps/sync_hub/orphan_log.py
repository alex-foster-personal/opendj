"""Orphaned changelog entries: one ERROR per new set, not one per entry.

A changelog entry whose row is gone is skipped (round 2 finding 4a; see
:func:`apps.sync_hub.engine_changes._walk_changelog_entries`). Logging each
skip at ERROR on every round buried every real error: silver's 249 entries
left by deleted ``spotify-pending:*`` tracks wrote 75,472 such lines in
seven days. A walk now reports its orphans together, with a count and up to
:data:`EXAMPLES_PER_REPORT` sample keys, and reports at ERROR only when it
meets an orphan this process has not reported for that database and
changelog yet. A repeat is one DEBUG line. The count itself still travels on
the round result (:attr:`apps.sync_hub.client_result.SyncResult.orphaned`,
:attr:`apps.sync_hub.engine_changes.ChangeBatch.skipped`), so the digest and
the status file stay honest while the log stays quiet.

The logger name stays ``apps.sync_hub.engine`` because
``tests/cloudsync/test_hub_sync_round3.py`` asserts on it.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Sequence

log = logging.getLogger("apps.sync_hub.engine")

EXAMPLES_PER_REPORT: int = 3

#: ``(database file, changelog) -> {"table row_pk"}`` reported at ERROR by
#: this process. Keyed by database so two libraries in one process (a hub
#: and its spokes in a test, or a hub serving several chunks) never silence
#: each other. Bounded by the number of orphaned entries, which is the very
#: number the ERROR asks an operator to bring down.
_reported: dict[tuple[str, str], set[str]] = {}
_reported_lock = threading.Lock()


def _database_of(conn: sqlite3.Connection) -> str:
    """The main database's file path, or ``":memory:"`` for an unnamed one."""
    for _seq, name, path in conn.execute("PRAGMA database_list").fetchall():
        if name == "main":
            return str(path) or ":memory:"
    return ":memory:"


def report_orphans(conn: sqlite3.Connection, changelog: str, orphans: Sequence[tuple[str, str]]) -> None:
    """Log one walk's orphaned ``(table, row_pk)`` entries: ERROR if any is new, else DEBUG."""
    if not orphans:
        return
    keys = [f"{table} {row_pk}" for table, row_pk in orphans]
    scope = (_database_of(conn), changelog)
    with _reported_lock:
        seen = _reported.setdefault(scope, set())
        new = [key for key in keys if key not in seen]
        seen.update(keys)
    if not new:
        log.debug(
            "%s: %d entr%s still point at rows which no longer exist; "
            "skipped again, already reported at ERROR by this process.",
            changelog,
            len(keys),
            "y" if len(keys) == 1 else "ies",
        )
        return
    log.error(
        "%s: %d entr%s each point at a row which no longer exists; skipping "
        "them (%d not reported before). Sample: %s. Deletes in the sync set "
        "are soft (ADR 04 c4), so something hard-deleted synced rows -- those "
        "rows will not reach any peer and the digest will say so. Repeats in "
        "this process are logged at DEBUG.",
        changelog,
        len(keys),
        "y" if len(keys) == 1 else "ies",
        len(new),
        ", ".join(new[:EXAMPLES_PER_REPORT]),
    )


def reset_for_tests() -> None:
    """Forget everything this process reported."""
    with _reported_lock:
        _reported.clear()


__all__ = ["EXAMPLES_PER_REPORT", "report_orphans", "reset_for_tests"]
