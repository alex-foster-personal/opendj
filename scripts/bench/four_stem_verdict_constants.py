"""Shared paths and constants for the four-stem bass verdict report."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
GPU_JSON: Path = REPO_ROOT / "scripts/bench/four_stem_gpu_matrix.json"
HW_JSON: Path = REPO_ROOT / "scripts/bench/four_stem_hw_agreement.json"
LADDER_JSON: Path = REPO_ROOT / "scripts/bench/ladder_4stem_all.json"
THROUGHPUT_JSON: Path = REPO_ROOT / "scripts/bench/tier_throughput.json"
FARM_PY: Path = REPO_ROOT / "scripts/modal_vocal_farm.py"
OUT_MD: Path = REPO_ROOT / "private-path-redacted"

STEMS: tuple[str, ...] = ("vocals", "drums", "bass", "other")
LADDER_ARMS: dict[str, str] = {"hdemucs_mmi": "hdemucs_mmi-ov25", "htdemucs": "htdemucs-ov25"}
TIER_OF: dict[str, str] = {"hdemucs_mmi": "M (current default)", "htdemucs": "LOCAL", "htdemucs_ft": "L"}
# Cost is quoted per 100 audio-hours on purpose: it needs no claim about how many
# tracks the library holds, and every population count in this repo's comments is
# a docstring rather than a measurement.
COST_AUDIO_HOURS: int = 100
SHORT: dict[str, str] = {
    "Al James - Schoolboy Facination": "Al James - Schoolboy",
    "The Easton Ellises - Falcon 69": "Easton Ellises - Falcon 69",
    "Triviul feat. The Fiend - Widow": "Triviul - Widow",
    "Zeno - Signs": "Zeno - Signs",
    "Punkdisco - Oral Hygiene": "Punkdisco - Oral Hygiene",
}
