"""Apply ``tracks.file_path`` updates through :class:`~apps.shared.state.writer.StateWriter`."""

from __future__ import annotations

import json
import shutil
import sqlite3
import time
from collections.abc import Sequence
from pathlib import Path

from apps.shared.state import db as state_db_mod
from apps.shared.state.writer import StateWriter

from apps.reconcile.relink_types import (
    MUTABLE_COLUMNS,
    TRACK_COLUMNS,
    Outcome,
    RelinkEntry,
)


def _read_track(conn: sqlite3.Connection, stable_id: str) -> dict[str, object] | None:
    cur = conn.execute(
        f"SELECT {', '.join(TRACK_COLUMNS)} FROM tracks WHERE stable_id = ? AND deleted_at IS NULL",
        (stable_id,),
    )
    row = cur.fetchone()
    return None if row is None else dict(zip(TRACK_COLUMNS, row, strict=False))


def update_file_path(
    writer: StateWriter,
    conn: sqlite3.Connection,
    *,
    stable_id: str,
    expected_current: str,
    new_value: str,
) -> Outcome:
    """Repoint one row's ``file_path`` through the state writer.

    Returns ``already`` when the row is already at ``new_value`` (idempotent
    re-run) and ``conflict`` when it holds something we did not expect -- the
    caller decides whether a conflict is fatal. Never overwrites a conflict.

    Raises when the post-write readback shows any column other than
    ``file_path``/``updated_at`` moved: that is a writer-contract violation and
    the caller's ``writer.transaction()`` unit must roll the batch back rather
    than log a lie.
    """
    before = _read_track(conn, stable_id)
    if before is None:
        return Outcome(stable_id, "conflict", "stable_id not present in tracks")
    current = before["file_path"]
    if current == new_value:
        return Outcome(stable_id, "already", "file_path already at target")
    if current != expected_current:
        return Outcome(
            stable_id,
            "conflict",
            f"file_path is {current!r}, expected {expected_current!r}",
        )

    artists_raw = before["artists_json"]
    artists = json.loads(artists_raw) if artists_raw else []
    if not isinstance(artists, list):
        raise TypeError(
            f"{stable_id}: artists_json is {type(artists).__name__}, not a list; "
            "refusing to round-trip it through the writer"
        )
    writer.upsert_track(
        stable_id=stable_id,
        stable_id_tier=str(before["stable_id_tier"]),
        title=before["title"],  # type: ignore[arg-type]
        artists=[str(a) for a in artists],
        album=before["album"],  # type: ignore[arg-type]
        isrc=before["isrc"],  # type: ignore[arg-type]
        duration_ms=before["duration_ms"],  # type: ignore[arg-type]
        file_path=new_value,
        content_hash=before["content_hash"],  # type: ignore[arg-type]
    )
    after = _read_track(conn, stable_id)
    if after is None:
        raise RuntimeError(f"{stable_id}: row vanished during its own update")
    drifted = [col for col in TRACK_COLUMNS if col not in MUTABLE_COLUMNS and after[col] != before[col]]
    if drifted:
        raise RuntimeError(f"{stable_id}: relink changed column(s) {drifted} beyond file_path; rolling back the batch")
    if after["file_path"] != new_value:
        raise RuntimeError(f"{stable_id}: file_path read back as {after['file_path']!r}, expected {new_value!r}")
    return Outcome(stable_id, "changed", f"{expected_current} -> {new_value}")


def apply_entries(
    db_path: Path,
    entries: Sequence[RelinkEntry],
    *,
    reverse: bool = False,
    tolerate_conflicts: bool = False,
    actor: str = "reconcile.relink",
) -> list[Outcome]:
    """Apply every entry in one ``writer.transaction()`` batch.

    ``reverse=True`` swaps old/new, which is exactly what ``relink-undo`` needs.
    Any exception (including the drift guard in :func:`update_file_path`) rolls
    the entire batch back -- there is no partially-applied state to reason about.
    A ``conflict`` outcome aborts the batch unless ``tolerate_conflicts`` is set
    (undo does set it: drift on one row must not block reverting the rest).
    """
    conn = state_db_mod.open_rw(db_path, apply_schema=False)
    outcomes: list[Outcome] = []
    try:
        with StateWriter(conn, actor=actor) as writer:
            with writer.transaction():
                for entry in entries:
                    src = entry.new_path if reverse else entry.old_path
                    dst = entry.old_path if reverse else entry.new_path
                    outcome = update_file_path(
                        writer,
                        conn,
                        stable_id=entry.stable_id,
                        expected_current=src,
                        new_value=dst,
                    )
                    if outcome.outcome == "conflict" and not tolerate_conflicts:
                        raise RuntimeError(
                            f"{entry.stable_id}: {outcome.detail} -- the DB drifted "
                            "since classification; batch rolled back"
                        )
                    outcomes.append(outcome)
    finally:
        conn.close()
    return outcomes


def backup_state_db(db_path: Path, backup_dir: Path) -> Path:
    """Timestamped copy of ``state.db`` -- the coarse rollback of last resort."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    dst = backup_dir / f"state.{time.strftime('%Y%m%dT%H%M%S')}.db"
    shutil.copy2(db_path, dst)
    if dst.stat().st_size != db_path.stat().st_size:
        raise RuntimeError(f"backup size mismatch: {dst}")
    return dst
