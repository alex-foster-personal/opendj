"""Reversal log read/write for relink runs."""

from __future__ import annotations

import csv
import os
import time
from collections.abc import Sequence
from pathlib import Path

from apps.reconcile.relink_types import (
    DRY_RUN_LOG_SUFFIX,
    LOG_COLUMNS,
    RelinkEntry,
)


def log_path_for(out_dir: Path, *, live: bool, stamp: str | None = None) -> Path:
    """``relink-log-<ts>.csv`` for a live run, ``...dryrun.csv`` otherwise.

    The dry-run name is distinct on purpose: ``relink-undo`` refuses a
    ``.dryrun.csv`` file outright, because reverting changes that were never
    applied would rewrite good paths with dead ones.
    """
    ts = stamp or time.strftime("%Y%m%dT%H%M%S")
    tail = ".csv" if live else DRY_RUN_LOG_SUFFIX
    return out_dir / f"relink-log-{ts}{tail}"


def write_log(entries: Sequence[RelinkEntry], out: Path) -> Path:
    """Write the reversal log and fsync it. Called BEFORE the first UPDATE."""
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(LOG_COLUMNS)
        for entry in entries:
            writer.writerow(entry.as_log_row())
        fh.flush()
        os.fsync(fh.fileno())
    return out


def read_log(path: Path) -> list[RelinkEntry]:
    """Parse a reversal log. Missing columns are an error, not a default."""
    if not path.exists():
        raise FileNotFoundError(f"reversal log not found: {path}")
    if path.name.endswith(DRY_RUN_LOG_SUFFIX):
        raise ValueError(
            f"{path.name} is a DRY-RUN log: those changes were never applied, "
            "so undoing them would overwrite live paths with dead ones"
        )
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        missing = set(LOG_COLUMNS) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path} is missing column(s): {sorted(missing)}")
        out: list[RelinkEntry] = []
        for row in reader:
            out.append(
                RelinkEntry(
                    stable_id=row["stable_id"],
                    old_path=row["old_path"],
                    new_path=row["new_path"],
                    tier=row["tier"],
                    confidence=float(row["confidence"]),
                    timestamp=row["timestamp"],
                )
            )
    return out
