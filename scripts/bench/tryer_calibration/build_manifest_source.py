"""Read-only live data dir access for calibration builds."""

from __future__ import annotations

import shutil
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path

from apps.autodj.http import TrackProfile, build_service
from apps.transition_score.http import AudioUnavailable, EngineTrackSource, ProfileReader
from scripts.bench.tryer_calibration.cached_source import CachedProfiles

_AUTODJ = build_service()


@dataclass
class ReadOnlyLiveSource:
    """Profiles from the running engine (GET), or from saved snapshots when ``profiles_dir`` is given (D10: no app
    needed); audio path and loudness from the live state.db, read only."""

    live_data_dir: Path
    profiles_dir: Path | None = None

    def __post_init__(self) -> None:
        self._profiles: ProfileReader = (
            EngineTrackSource(self.live_data_dir, _AUTODJ)
            if self.profiles_dir is None
            else CachedProfiles(self.profiles_dir)
        )

    def profile(self, stable_id: str) -> TrackProfile:
        profile = self._profiles.profile(stable_id)
        if profile.lufs is not None:
            return profile
        db = self.live_data_dir / "state" / "state.db"
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
            row = conn.execute(
                "SELECT value FROM analysis_projection WHERE stable_id = ? AND field = 'loudness_lufs' AND status = 'ok'",
                (stable_id,),
            ).fetchone()
        if row is None:
            return profile  # the profile keeps its own lufs_reason; nothing is invented
        return replace(profile, lufs=float(row[0]), lufs_reason=None)

    def audio_path(self, stable_id: str) -> Path:
        from apps.stems.cli import resolve_audio_path  # opens state.db mode=ro

        try:
            return resolve_audio_path(self.live_data_dir, stable_id)
        except FileNotFoundError as error:  # this track's audio is not here: skip the pair, never the build
            raise AudioUnavailable(stable_id) from error


def free_gb(path: Path) -> float:
    return shutil.disk_usage(path).free / 1e9
