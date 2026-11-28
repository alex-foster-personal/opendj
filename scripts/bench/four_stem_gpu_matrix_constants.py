"""Shared paths and knobs for the four-stem GPU matrix runner."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
TRACKS_DIR: Path = REPO_ROOT / ".tmp/bench/4stem-matrix/tracks"
GATE_JSONS: tuple[Path, ...] = (
    REPO_ROOT / "scripts/bench/stem_content_gate.json",
    REPO_ROOT / "scripts/bench/stem_content_gate_round2.json",
)
DEFAULT_OUT_JSON: Path = REPO_ROOT / "scripts/bench/four_stem_gpu_matrix.json"
GENRE_OUT_JSON: Path = REPO_ROOT / "scripts/bench/four_stem_genre_matrix.json"

GPU: str = "H100"
