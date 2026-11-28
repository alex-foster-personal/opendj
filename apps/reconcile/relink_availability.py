"""Before/after library availability counts for relink runs."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from apps.reconcile import match
from apps.shared.state import db as state_db_mod


@dataclass(slots=True)
class Availability:
    """How many rows resolve on disk right now."""

    total: int
    present: int
    awaiting_volume: int

    @property
    def missing(self) -> int:
        return self.total - self.present


def measure_availability(db_path: Path) -> Availability:
    """Count rows whose ``file_path`` resolves, read-only.

    Deliberately the crudest possible predicate (``os.path.exists``) so the
    before/after numbers are reproducible by anyone with a sqlite shell, not an
    artefact of this module's classification.
    """
    conn = state_db_mod.open_ro(db_path)
    try:
        rows = conn.execute("SELECT file_path FROM tracks WHERE deleted_at IS NULL").fetchall()
    finally:
        conn.close()
    mounted = match.mounted_volume_names()
    present = 0
    awaiting = 0
    for (path,) in rows:
        if path and os.path.exists(path):
            present += 1
            continue
        if match.unmounted_volume_of(path, mounted) is not None:
            awaiting += 1
    return Availability(total=len(rows), present=present, awaiting_volume=awaiting)
