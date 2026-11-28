"""The own beatgrid backfill's BPM range: the track's own override, the Settings band, or today's band.

Split out of `own_beatgrid.py` to keep that module under the file-size ceiling.
The override is the user's own choice (`apps.shared.state.analysis_range`,
ANALYSIS-11723), never another program's analysis.

-Claude
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from apps.analysis_beatgrid.bpm import OCTAVE_RANGE_MAX_BPM, OCTAVE_RANGE_MIN_BPM
from apps.shared.state import analysis_range

from .analysis_prefs import AnalysisPrefs, global_bpm_range, read_analysis_prefs

log = logging.getLogger("apps.analysis.backends.own_beatgrid")


def track_bpm_range(stable_id: str, db_path: Path | None = None) -> tuple[float, float] | None:
    """The track's own range, or None. No state.db (a bench host) means none; a corrupt row raises."""
    from apps.shared.state.db import open_ro

    try:
        conn = open_ro(db_path)
    except (FileNotFoundError, sqlite3.OperationalError) as exc:
        log.info("no BPM range override for %s: state.db unavailable (%s)", stable_id, exc)
        return None
    try:
        stored = analysis_range.read(conn, stable_id)
    finally:
        conn.close()
    return analysis_range.bounds(stored) if stored is not None else None


def producer_bpm_range(stable_id: str, prefs: AnalysisPrefs, db_path: Path | None = None) -> tuple[float, float] | None:
    """The range handed to the producer: the track's own, else the Settings band (#10256),
    else None (today's band, unchanged)."""
    return track_bpm_range(stable_id, db_path) or global_bpm_range(prefs)


def resolve_bpm_range(
    stable_id: str, db_path: Path | None = None, prefs: AnalysisPrefs | None = None
) -> tuple[float, float]:
    """The range the producer analyzes this track in: its own, else the Settings band, else today's."""
    prefs = read_analysis_prefs() if prefs is None else prefs
    return producer_bpm_range(stable_id, prefs, db_path) or (OCTAVE_RANGE_MIN_BPM, OCTAVE_RANGE_MAX_BPM)
