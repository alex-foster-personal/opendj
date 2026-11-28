"""Atomic connection-level staging for a djay rating batch."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from apps.sync.safety import SafetyAbort

StageTarget = Callable[[sqlite3.Connection, str, int], int]
SetExecution = Callable[[str, str, str, str], None]
_OPERATION_ERRORS = (AttributeError, KeyError, LookupError, OSError, RuntimeError, sqlite3.Error, TypeError, ValueError)


class _CommitFailure(SafetyAbort):
    """Identify a failed commit so cleanup does not label rows rolled back."""


def _raise_commit_failure(error: BaseException, rollback_error: BaseException | None = None) -> None:
    if rollback_error is None:
        message = f"djay rating batch commit failed: {error}"
    else:
        message = f"djay rating batch commit failed and rollback failed: {rollback_error}"
    raise _CommitFailure(message) from error


def _commit(con: sqlite3.Connection, staged_ids: list[str], set_execution: SetExecution) -> None:
    try:
        con.commit()
    except _OPERATION_ERRORS as exc:
        for target_id in staged_ids:
            set_execution("djay", target_id, "failed", "write_failed")
        try:
            con.rollback()
        except _OPERATION_ERRORS as rollback_error:
            _raise_commit_failure(exc, rollback_error)
        _raise_commit_failure(exc)


def _cleanup(
    con: sqlite3.Connection | None,
    staged_ids: list[str],
    set_execution: SetExecution,
    *,
    mark_rolled_back: bool,
) -> None:
    if con is not None and con.in_transaction:
        try:
            con.rollback()
        except _OPERATION_ERRORS as exc:
            for target_id in staged_ids:
                set_execution("djay", target_id, "failed", "write_failed")
            raise SafetyAbort(f"djay rating batch rollback failed: {exc}") from exc
    if mark_rolled_back:
        for target_id in staged_ids:
            set_execution("djay", target_id, "rolled_back", "batch_rolled_back")


def _open(db_path: Path) -> sqlite3.Connection:
    con: sqlite3.Connection | None = None
    try:
        con = sqlite3.connect(str(db_path))
        con.execute("BEGIN IMMEDIATE")
    except _OPERATION_ERRORS as exc:
        if con is not None:
            with suppress(_OPERATION_ERRORS):
                con.rollback()
            with suppress(_OPERATION_ERRORS):
                con.close()
        raise SafetyAbort(f"djay rating batch could not begin transaction: {exc}") from exc
    else:
        return con


def stage_djay_rating_targets(
    targets: list[tuple[str, int]],
    *,
    db_path: Path,
    stage_target: StageTarget,
    set_execution: SetExecution,
) -> dict[str, int]:
    """Stage every target, commit once, and return priors for verification."""
    con: sqlite3.Connection | None = None
    staged_ids: list[str] = []
    priors: dict[str, int] = {}
    try:
        con = _open(db_path)
        for uuid, rating in targets:
            target_id = str(uuid)
            priors[target_id] = stage_target(con, target_id, rating)
            staged_ids.append(target_id)
        _commit(con, staged_ids, set_execution)
        for target_id in staged_ids:
            set_execution("djay", target_id, "written_unverified", "verification_not_reached")
    except _CommitFailure:
        _cleanup(con, staged_ids, set_execution, mark_rolled_back=False)
        raise
    except SafetyAbort:
        _cleanup(con, staged_ids, set_execution, mark_rolled_back=True)
        raise
    finally:
        if con is not None:
            with suppress(_OPERATION_ERRORS):
                con.close()
    return priors
