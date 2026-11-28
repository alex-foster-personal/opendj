"""Score cells and run demucs / RoFormer measurement loops on Modal."""

from __future__ import annotations

import contextlib
import gc
import io
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import sys

from scripts.bench.four_stem_gpu_matrix_constants import GPU, REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "scripts/bench"))
from four_stem_common import (  # noqa: E402
    OVERLAP,
    ROFORMER_STEM_ESTIMATE,
    ROFORMER_VIPERX_1296,
    SHIFTS,
    STEMS,
)


def _mono_read(source: Any) -> tuple[Any, int]:
    from scripts.bench import four_stem_gpu_matrix as entry

    return entry._mono_read(source)


def _si_sdr_db(reference: Any, estimate: Any) -> float:
    from scripts.bench import four_stem_gpu_matrix as entry

    return entry._si_sdr_db(reference, estimate)


def _persist(cell: dict[str, Any]) -> None:
    from scripts.bench import four_stem_gpu_matrix as entry

    entry._persist(cell)


def _load_track_truth(track_dir: Path) -> tuple[Any, int, dict[str, Any]]:
    from scripts.bench import four_stem_gpu_matrix as entry

    return entry._load_track_truth(track_dir)


def _score_model_cell(
    farm: Any,
    track_dir: Path,
    model: str,
    mixture_bytes: bytes,
    truth: dict[str, Any],
    window_samples: int,
) -> dict[str, Any]:
    track = track_dir.name
    print(f"[gpu] {track} :: {model}", flush=True)
    result = farm.separate_track.remote(
        mixture_bytes,
        f"4stem-{model}",
        "mixture.wav",
        model,
        OVERLAP,
        SHIFTS,
        "asset-store",  # the only dest that hands the stem bytes back
        str(track_dir / "mixture.wav"),
        {"tag": f"{model}-ov{OVERLAP}", "model": model, "overlap": OVERLAP, "shifts": SHIFTS, "rung": -1},
        "",
        "flac",
    )
    if "error" in result:
        raise SystemExit(f"error: {track}/{model}: {result['error']}")
    if "stems" not in result:
        raise SystemExit(f"error: {track}/{model}: farm returned no stems")
    scores: dict[str, float] = {}
    for stem in STEMS:
        estimate, _rate = _mono_read(io.BytesIO(result["stems"][stem]))
        if len(estimate) != window_samples:
            raise SystemExit(
                f"error: {track}/{model} {stem} came back {len(estimate)} samples, window is {window_samples}"
            )
        scores[stem] = _si_sdr_db(truth[stem], estimate)
        del estimate
    cell = {
        "track": track,
        "model": model,
        "gpu": GPU,
        "si_sdr": scores,
        "separate_s": result["timings"]["separate_s"],
        "load_s": result["timings"]["load_s"],
        "container_s": result["container_s"],
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    _persist(cell)  # the moment it exists, before anything else
    print(
        "      "
        + "  ".join(f"{s}={scores[s]:+.3f}" for s in STEMS)
        + f"   sep {cell['separate_s']}s container {cell['container_s']}s",
        flush=True,
    )
    del result
    return cell


def _score_roformer_cell(
    spike: Any,
    track_dir: Path,
    mixture_bytes: bytes,
    truth: dict[str, Any],
    window_samples: int,
    run_id: str,
) -> dict[str, Any]:
    track = track_dir.name
    model = ROFORMER_VIPERX_1296
    print(f"[gpu] {track} :: {model} (modal_roformer_spike)", flush=True)
    overlap_rf = 8
    segment_size = 256
    config_tag = f"bs-roformer-viperx1296-ov{overlap_rf}-seg{segment_size}"
    result = spike.separate_track.remote(
        mixture_bytes,
        f"4stem-{model}",
        track_dir.name.replace(" ", "-")[:80],
        spike.BS_ROFORMER_VIPERX_1296,
        overlap_rf,
        segment_size,
        False,
        0,
        config_tag,
        str(track_dir / "mixture.wav"),
        "flac",
        run_id,
    )
    if "error" in result:
        raise SystemExit(f"error: {track}/{model}: {result['error']}")
    scores: dict[str, float] = {}
    for stem in STEMS:
        est_key = ROFORMER_STEM_ESTIMATE[stem]
        estimate, _rate = _mono_read(io.BytesIO(result[est_key]))
        if len(estimate) != window_samples:
            raise SystemExit(
                f"error: {track}/{model} {stem} ({est_key}) came back {len(estimate)} "
                f"samples, window is {window_samples}"
            )
        scores[stem] = _si_sdr_db(truth[stem], estimate)
        del estimate
    cell = {
        "track": track,
        "model": model,
        "gpu": GPU,
        "si_sdr": scores,
        "separate_s": result["meta"]["timings"]["separate_s"],
        "load_s": result["meta"]["timings"]["load_s"],
        "container_s": result["gpu_s"],
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    _persist(cell)
    print(
        "      "
        + "  ".join(f"{s}={scores[s]:+.3f}" for s in STEMS)
        + f"   sep {cell['separate_s']}s container {cell['container_s']}s",
        flush=True,
    )
    del result
    return cell


def _measure_demucs_matrix(
    farm: Any,
    demucs_models: tuple[str, ...],
    track_dirs: list[Path],
    done: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, dict[str, float]]:
    # ONE TRACK RESIDENT AT A TIME. The first version of this loop hoisted every
    # track's truth arrays and mixture bytes above the modal context, which on a
    # 5-track run was already ~0.5 GB of float64 and would scale linearly with the
    # sample. This Mac is deep in swap, so the audio for a track is loaded, scored
    # and dropped before the next track is opened.
    # Do not open a modal app just to re-read the cache: a fully resumed run
    # should cost nothing at all.
    floors: dict[str, dict[str, float]] = {}
    any_todo = any((d.name, m) not in done for d in track_dirs for m in demucs_models)
    with farm.app.run() if any_todo else contextlib.nullcontext():
        for track_dir in track_dirs:
            track = track_dir.name
            mix_mono, window_samples, truth = _load_track_truth(track_dir)
            floors[track] = {s: _si_sdr_db(truth[s], mix_mono) for s in STEMS}
            del mix_mono

            todo = [m for m in demucs_models if (track, m) not in done]
            mixture_bytes = (track_dir / "mixture.wav").read_bytes() if todo else b""
            for model in todo:
                cell = _score_model_cell(farm, track_dir, model, mixture_bytes, truth, window_samples)
                done[(track, model)] = cell
            del truth, mixture_bytes
            gc.collect()
    return floors


def _measure_roformer_matrix(
    spike: Any,
    track_dirs: list[Path],
    done: dict[tuple[str, str], dict[str, Any]],
    run_id: str,
) -> None:
    any_todo = any((d.name, ROFORMER_VIPERX_1296) not in done for d in track_dirs)
    with spike.app.run() if any_todo else contextlib.nullcontext():
        if any_todo:
            # from_name is lazy: hydrate so the Dict exists before a remote opens it with create=False.
            spike._progress_dict(run_id, create=True).hydrate()
        for track_dir in track_dirs:
            track = track_dir.name
            if (track, ROFORMER_VIPERX_1296) in done:
                continue
            _, window_samples, truth = _load_track_truth(track_dir)
            mixture_bytes = (track_dir / "mixture.wav").read_bytes()
            cell = _score_roformer_cell(spike, track_dir, mixture_bytes, truth, window_samples, run_id)
            done[(track, ROFORMER_VIPERX_1296)] = cell
            del truth, mixture_bytes
            gc.collect()
