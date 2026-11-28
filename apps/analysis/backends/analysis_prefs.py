"""The Settings > Analysis prefs the own beatgrid producer reads (#10256).

Two keys in `state/ui-prefs.json`, written by the webui's ui-prefs route:
`analysis_bpm_range` (a rekordbox-style BPM range preset, the global band a track
is analyzed in when it has no range of its own) and `analysis_grid_mode`
(`auto` serves the configured fitter, `fixed` one tempo, `dynamic` a tempo map).
The producer reads them once at the start of each job, so only tracks analyzed
after a change are affected.

A missing or unreadable prefs file means the defaults (a bench host has none);
a key holding an unknown value raises naming the file, rather than analyzing
with a range or fitter nobody chose.

-Claude
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, NamedTuple

from apps.analysis_beatgrid.bpm import OCTAVE_RANGE_MAX_BPM, OCTAVE_RANGE_MIN_BPM
from apps.analysis_beatgrid.grid_fit import GRID_FIT_CONST_REGIONS, GRID_FIT_LINE

BPM_RANGE_KEY = "analysis_bpm_range"
GRID_MODE_KEY = "analysis_grid_mode"

#: Global band presets (rekordbox Preferences > Analysis offers the last four);
#: the first is today's band, `bpm.py` OCTAVE_RANGE_MIN_BPM..OCTAVE_RANGE_MAX_BPM.
BPM_RANGE_PRESETS: tuple[str, ...] = ("70-180", "70-140", "78-156", "85-170", "93-186")
DEFAULT_BPM_RANGE = "70-180"

GRID_MODES: tuple[str, ...] = ("auto", "fixed", "dynamic")
DEFAULT_GRID_MODE = "auto"

#: The fitter each non-auto grid mode serves: one tempo is the fitted line, a
#: tempo map is the constant-region recipe.
GRID_FIT_BY_MODE: dict[str, str] = {"fixed": GRID_FIT_LINE, "dynamic": GRID_FIT_CONST_REGIONS}


class AnalysisPrefs(NamedTuple):
    bpm_range: str
    grid_mode: str


def prefs_path(data_dir: Path | None = None) -> Path:
    """`state/ui-prefs.json` under `data_dir`, or under the app's DATA_DIR."""
    if data_dir is None:
        from apps.shared.paths import DATA_DIR

        data_dir = DATA_DIR
    return data_dir / "state" / "ui-prefs.json"


def _read_raw(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _checked(raw: dict[str, Any], key: str, allowed: tuple[str, ...], default: str, path: Path) -> str:
    value = raw.get(key, default)
    if value not in allowed:
        raise ValueError(f"{key} in {path} (ui-prefs.json) must be one of {allowed}, got {value!r}")
    return str(value)


def read_analysis_prefs(path: Path | None = None) -> AnalysisPrefs:
    """Both Analysis prefs from ui-prefs.json, defaults when absent; an unknown value raises."""
    path = prefs_path() if path is None else path
    raw = _read_raw(path)
    return AnalysisPrefs(
        bpm_range=_checked(raw, BPM_RANGE_KEY, BPM_RANGE_PRESETS, DEFAULT_BPM_RANGE, path),
        grid_mode=_checked(raw, GRID_MODE_KEY, GRID_MODES, DEFAULT_GRID_MODE, path),
    )


def bpm_range_bounds(preset: str) -> tuple[float, float]:
    """`"85-170"` -> `(85.0, 170.0)`; refuses a name that is not a preset."""
    if preset not in BPM_RANGE_PRESETS:
        raise ValueError(f"{BPM_RANGE_KEY} must be one of {BPM_RANGE_PRESETS}, got {preset!r}")
    low, high = preset.split("-")
    return float(low), float(high)


def global_bpm_range(prefs: AnalysisPrefs) -> tuple[float, float] | None:
    """The global band a track without its own range is analyzed in, or None for today's band."""
    bounds = bpm_range_bounds(prefs.bpm_range)
    if bounds == (OCTAVE_RANGE_MIN_BPM, OCTAVE_RANGE_MAX_BPM):
        return None
    return bounds


__all__ = [
    "BPM_RANGE_KEY",
    "BPM_RANGE_PRESETS",
    "DEFAULT_BPM_RANGE",
    "DEFAULT_GRID_MODE",
    "GRID_FIT_BY_MODE",
    "GRID_MODES",
    "GRID_MODE_KEY",
    "AnalysisPrefs",
    "bpm_range_bounds",
    "global_bpm_range",
    "prefs_path",
    "read_analysis_prefs",
]
