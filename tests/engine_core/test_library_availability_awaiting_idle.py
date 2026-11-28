"""Rows awaiting an unmounted volume are probed once per change of the mounted volumes, not every idle poll.

PERF-MON16 round 2: silver's library has 3,717 tracks on a volume that is not mounted. They count as
pending, so the worker's idle poll (every 0.25 s) woke a round that re-probed and re-wrote all of them,
forever, holding the state writer and a core from engine start onwards.

Regression one-liners:
  - [if] an awaiting-volume row is re-probed while the mounted volumes stay the same [then] broken, [else stop].
  - [if] a volume mounts under a running worker and its rows do not reclassify [then] broken, [else stop].
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from apps.engine_core.library_availability import LibraryAvailabilityWorker
from apps.shared.state import db as state_db
from tests.engine_core.availability_test_support import (  # noqa: F401  # fixtures
    _stable,
    _upsert_track,
    data_dir,
    state_db_path,
)
from tests.waits import THREAD_HANG_GUARD_S

pytestmark = pytest.mark.requirement("PERF-15176")

#: Eight idle polls at 0.25 s: the old loop re-probed the row several times in this window.
QUIET_WINDOW_S = 2.0


def _availability(db_path: Path, stable_id: str) -> tuple[str, str]:
    conn = state_db.open_rw(db_path)
    try:
        return conn.execute(
            "SELECT state, checked_at FROM track_availability WHERE stable_id = ?", (stable_id,)
        ).fetchone()
    finally:
        conn.close()


def _wait_state(db_path: Path, stable_id: str, want: str) -> tuple[str, str]:
    started = time.monotonic()
    while time.monotonic() - started < THREAD_HANG_GUARD_S:
        row = _availability(db_path, stable_id) if db_path.is_file() else None
        if row is not None and row[0] == want:
            return row
        time.sleep(0.05)
    raise AssertionError(f"row never reached {want!r}")


def test_awaiting_volume_rows_rest_until_the_mounted_volumes_change(
    data_dir: Path,  # noqa: F811
    state_db_path: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    """[if] an awaiting row is re-probed with no mount change, or a mount is missed [then] broken, [else stop]."""
    volumes_root = tmp_path / "Volumes"
    volumes_root.mkdir()
    music = volumes_root / "PERF16VOL" / "Music"
    sid = _stable("w")
    conn = state_db.open_rw(state_db_path)
    try:
        _upsert_track(conn, sid, str(music / "a.mp3"))
    finally:
        conn.close()

    worker = LibraryAvailabilityWorker(data_dir, batch_size=10, volumes_root=str(volumes_root))
    worker.start()
    try:
        _, first_checked = _wait_state(state_db_path, sid, "awaiting_volume")
        time.sleep(QUIET_WINDOW_S)
        assert _availability(state_db_path, sid) == ("awaiting_volume", first_checked), (
            "the awaiting row was re-probed although no volume mounted or unmounted"
        )
        music.mkdir(parents=True)
        (music / "a.mp3").write_bytes(b"\x00")
        _wait_state(state_db_path, sid, "present")
    finally:
        worker.stop()
