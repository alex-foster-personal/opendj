"""Audio IO, resume cache, and gated track loading for the GPU matrix."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from scripts.bench.four_stem_gpu_matrix_constants import GATE_JSONS, GPU, REPO_ROOT, TRACKS_DIR

sys.path.insert(0, str(REPO_ROOT / "scripts/bench"))
from four_stem_common import STEMS, gate_flags  # noqa: E402


def _cell_cache_path() -> Path:
    """Resolve the cell cache from the entry module so tests can monkeypatch it."""
    from scripts.bench import four_stem_gpu_matrix as entry

    return entry.CELL_CACHE


def _si_sdr_db(reference: Any, estimate: Any) -> float:
    """Byte-for-byte the scorer four_stem_model_matrix.py uses, so the CPU and
    GPU cubes are comparable and both stay comparable with ladder_4stem_all."""
    import fast_bss_eval.numpy as fast_bss_eval_numpy
    import numpy as np

    n = min(len(reference), len(estimate))
    if n == 0:
        raise RuntimeError("zero-length overlap between reference and estimate")
    score = fast_bss_eval_numpy.si_sdr(reference[:n][None, :], estimate[:n][None, :])
    return round(float(np.asarray(score).reshape(-1)[0]), 3)


def _mono_read(source: Any) -> tuple[Any, int]:
    import soundfile as sf

    audio, rate = sf.read(source, dtype="float64", always_2d=True)
    return audio.mean(axis=1), int(rate)


def _load_cells() -> dict[tuple[str, str], dict[str, Any]]:
    cell_cache = _cell_cache_path()
    done: dict[tuple[str, str], dict[str, Any]] = {}
    if not cell_cache.is_file():
        return done
    for line in cell_cache.read_text().splitlines():
        if line.strip():
            cell = json.loads(line)
            if cell["gpu"] == GPU:
                done[(cell["track"], cell["model"])] = cell
    return done


def _persist(cell: dict[str, Any]) -> None:
    cell_cache = _cell_cache_path()
    cell_cache.parent.mkdir(parents=True, exist_ok=True)
    with cell_cache.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(cell) + "\n")


def _load_gated_tracks(
    track_filter: set[str] | None,
) -> tuple[dict[str, dict[str, Any]], list[Path]]:
    flags = gate_flags(*GATE_JSONS)
    track_dirs = sorted(d for d in TRACKS_DIR.iterdir() if d.is_dir())
    if track_filter is not None:
        track_dirs = [d for d in track_dirs if d.name in track_filter]
        unknown = track_filter - {d.name for d in track_dirs}
        if unknown:
            raise SystemExit(f"error: no such track dir under {TRACKS_DIR}: {sorted(unknown)}")
    if not track_dirs:
        raise SystemExit(f"error: no track windows under {TRACKS_DIR}")

    for track_dir in track_dirs:
        if track_dir.name not in flags:
            raise SystemExit(f"error: {track_dir.name} has no gate row; its window was never gated")
    return flags, track_dirs


def _load_track_truth(track_dir: Path) -> tuple[Any, int, dict[str, Any]]:
    from scripts.bench import four_stem_gpu_matrix as entry

    track = track_dir.name
    mix_mono, rate = entry._mono_read(str(track_dir / "mixture.wav"))
    window_samples = len(mix_mono)
    truth: dict[str, Any] = {}
    for stem in STEMS:
        audio, stem_rate = entry._mono_read(str(track_dir / f"{stem}.wav"))
        if stem_rate != rate:
            raise SystemExit(f"error: {track} true {stem} is {stem_rate} Hz, mixture is {rate} Hz")
        if len(audio) != window_samples:
            raise SystemExit(
                f"error: {track} true {stem} is {len(audio)} samples, mixture is "
                f"{window_samples} -- the window is not sample-aligned"
            )
        truth[stem] = audio
    return mix_mono, window_samples, truth
