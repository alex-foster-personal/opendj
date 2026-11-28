"""Assemble the measurement cube and serialize the JSON report."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts.bench.four_stem_gpu_matrix_constants import GPU, REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "scripts/bench"))
from four_stem_common import (  # noqa: E402
    AUDIBILITY_DB,
    DEFAULT_MODEL,
    OVERLAP,
    ROFORMER_ARMS,
    ROFORMER_STEM_ESTIMATE,
    ROFORMER_VIPERX_1296,
    SHIFTS,
    STEMS,
    assert_cube_complete,
    paired_deltas,
    paired_deltas_by_genre,
    track_genres,
)


@dataclass(frozen=True, slots=True)
class _GpuMatrixPayloadInputs:
    farm: Any | None
    spike: Any | None
    flags: dict[str, dict[str, Any]]
    floors: dict[str, dict[str, float]]
    cube: dict[str, dict[str, dict[str, float]]]
    timings: list[dict[str, Any]]
    container_s_total: float
    active_models: tuple[str, ...]
    out_path: Path
    roformer_run_id: str | None


def _assemble_cube(
    track_dirs: list[Path],
    done: dict[tuple[str, str], dict[str, Any]],
    active_models: tuple[str, ...],
) -> tuple[dict[str, dict[str, dict[str, float]]], list[dict[str, Any]], float]:
    cube: dict[str, dict[str, dict[str, float]]] = {}
    timings: list[dict[str, Any]] = []
    container_s_total = 0.0
    for track_dir in track_dirs:
        track = track_dir.name
        cube[track] = {}
        for model in active_models:
            cell = done.get((track, model))
            if cell is None:
                raise RuntimeError(f"{track}/{model} never measured, the cube has a hole")
            missing = [s for s in STEMS if s not in cell["si_sdr"]]
            if missing:
                raise RuntimeError(f"{track}/{model} has no score for {missing}")
            cube[track][model] = cell["si_sdr"]
            container_s_total += float(cell["container_s"])
            timings.append(
                {
                    "track": track,
                    "model": model,
                    "separate_s": cell["separate_s"],
                    "load_s": cell["load_s"],
                    "container_s": cell["container_s"],
                    # The window is 60s, so separate_s IS seconds per audio-minute.
                    "gpu_s_per_audio_minute": round(float(cell["separate_s"]), 2),
                }
            )
    return cube, timings, container_s_total


def _build_payload(ctx: _GpuMatrixPayloadInputs) -> dict[str, Any]:
    farm = ctx.farm
    spike = ctx.spike
    flags = ctx.flags
    floors = ctx.floors
    cube = ctx.cube
    timings = ctx.timings
    container_s_total = ctx.container_s_total
    active_models = ctx.active_models
    out_path = ctx.out_path
    roformer_run_id = ctx.roformer_run_id
    tg = track_genres(cube.keys())
    assert_cube_complete(cube, active_models)
    arm_layouts: dict[str, Any] = {}
    for m in active_models:
        if m in ROFORMER_ARMS:
            arm_layouts[m] = {
                "layout": "roformer2",
                "stem_estimates": dict(ROFORMER_STEM_ESTIMATE),
            }
        else:
            arm_layouts[m] = {"layout": "demucs4", "stem_estimates": {s: s for s in STEMS}}

    knobs: dict[str, Any] = {
        "demucs": {"overlap": OVERLAP, "shifts": SHIFTS, "sample_rate_hz": 44100},
    }
    if spike is not None and ROFORMER_VIPERX_1296 in active_models:
        knobs["roformer_mdxc"] = {
            "checkpoint": spike.BS_ROFORMER_VIPERX_1296,
            "overlap": 8,
            "segment_size": 256,
            "override_segment_size": False,
            "pitch_shift": 0,
            "force_format": "flac",
            "run_id": roformer_run_id,
        }

    usd_rate: float
    if farm is not None:
        usd_rate = float(farm._gpu_usd_per_s())
    elif spike is not None:
        usd_rate = float(spike._GPU_USD_PER_S[spike.GPU_KIND])
    else:
        raise RuntimeError("internal: neither farm nor spike for cost rate")

    runners: list[str] = []
    if farm is not None:
        runners.append("scripts/modal_vocal_farm.py::separate_track (the production entrypoint)")
    if spike is not None:
        runners.append("scripts/modal_roformer_spike.py::separate_track (BS-RoFormer viperx-1296)")

    return {
        "question": (
            "Does the per-stem model inversion in ladder_4stem_all.json (plain htdemucs "
            "wins bass by 0.775 dB, hdemucs_mmi wins vocals by 0.790) hold across tracks, "
            "and where does the never-scored htdemucs_ft land per stem?"
        ),
        "dataset": "MUSDB18-HQ test",
        "reference_kind": "TRUE MUSDB18-HQ stem",
        "window_length_s": 60.0,
        "windows_chosen_by": "scripts/bench/stem_content_gate.py, before any model score existed",
        "windows_verified_by": ".tmp/bench/4stem-matrix/verify_fetch.py",
        "knobs": knobs,
        "default_model": DEFAULT_MODEL,
        "models": list(active_models),
        "track_genres": tg,
        "arm_layouts": arm_layouts,
        "audibility_bar_db": AUDIBILITY_DB,
        "device": "cuda",
        "hardware": f"Modal {GPU}",
        "runner": " + ".join(runners),
        "n_tracks": len(cube),
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "gate": {t: flags[t] for t in cube},
        "mixture_floor_si_sdr": floors,
        "si_sdr": cube,
        "paired_deltas_vs_default": paired_deltas(cube, flags, models=active_models),
        "paired_deltas_vs_default_by_genre": paired_deltas_by_genre(cube, flags, tg, models=active_models),
        "timings": timings,
        "container_s_total": round(container_s_total, 1),
        "gpu_usd_spent": round(container_s_total * usd_rate, 4),
        "json_out": str(out_path.relative_to(REPO_ROOT)),
    }


def _print_score_tables(
    cube: dict[str, dict[str, dict[str, float]]],
    floors: dict[str, dict[str, float]],
    flags: dict[str, dict[str, Any]],
    payload: dict[str, Any],
    active_models: tuple[str, ...],
    out_json: Path,
) -> None:
    width = max(len(t) for t in cube) + 2
    for stem in STEMS:
        print(f"\n=== {stem} (SI-SDR dB vs TRUE stem, 60s window, {GPU}) ===")
        print("track".ljust(width) + "".join(m.rjust(14) for m in active_models) + "         floor  gated")
        for track in sorted(cube):
            row = track.ljust(width)
            row += "".join(f"{cube[track][m][stem]:14.3f}" for m in active_models)
            row += f"{floors[track][stem]:14.3f}"
            row += "  yes" if flags[track]["stem_passed"][stem] else "   NO"
            print(row)
    print(f"\ncontainer {payload['container_s_total']}s on {GPU} = ${payload['gpu_usd_spent']}")
    print(f"[OK] wrote {out_json}")
