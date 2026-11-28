"""The four-stem model bake-off ON THE PRODUCTION CARD (Modal H100).

THE QUESTION. scripts/bench/ladder_4stem_all.json scored four stems on ONE track
and the model ranking INVERTED per stem: hdemucs_mmi won vocals by 0.790 dB while
plain htdemucs won bass by 0.775 dB. The library default (hdemucs_mmi, tier M)
was chosen on VOCAL SI-SDR alone, the bass gap is roughly 4x this project's
0.2 dB audibility bar, and htdemucs_ft (tier L) was never scored per stem at all.
n=1 on a laptop CPU cannot tell an inversion from noise.

WHAT IS VARIED: the model, and only the model. overlap 0.25, shifts 0, 44.1 kHz,
one pass per (track, model) on ONE card -- the same knobs apps/stems/tiers.py
ships for LOCAL / M / L. Holding the card constant matters for the same reason
tiers.py holds it constant: a model comparison spread across hardware conflates
quality with silicon.

WHAT IS SCORED: SI-SDR against the TRUE MUSDB18-HQ stem, never against another
separator's output. Scoring against a self-generated reference produced a +7 dB
artifact earlier in this project's history.

WHY THE FARM ENTRYPOINT AND NOT A FRESH MODAL APP: separate_track is what
production actually runs, its image already bakes all three checkpoints (so no
cold weight download is charged to this measurement), and reusing it means the
thing measured is the thing shipped.

THE PER-STEM GATE IS PART OF THE RESULT, not a pre-filter. Every cell is scored;
every cell carries whether THAT stem cleared stem_content_gate.py in its window.
A stem buried in its own window scores toward the mixture floor, so its delta is
not evidence -- but it stays visible instead of being quietly dropped.

SANITY ANCHOR: the do-nothing arm (the mixture graded as if it were the stem) is
computed per (track, stem). A test that cannot separate the models from doing
nothing is broken, and this is how that shows up.

Requirements (mini-PRD):
  ✔︎ ✅ 🎯 SI-SDR for every (track, model, stem) against the TRUE stem, on one card
    [if] a requested model is not baked into the farm image [then ⛔️] refuse
         BEFORE any GPU spend
    [if] the farm hydrated on a different card [then ⛔️] refuse, rather than
         attribute the measurement to the wrong silicon
    [if] a returned stem is not the window's length [then ⛔️] RuntimeError
  ✔︎ ✅ 🎯 every cell persisted the MOMENT it exists
    [if] the run is killed mid-matrix [then] finished cells survive in the JSONL
         and a re-run resumes instead of re-billing them
  ✔︎ ✅ 🎯 paired per-track deltas against the default model, gated cells only
    [if] any (track, model) cell is missing [then ⛔️] RuntimeError, never a hole
  → the CPU-vs-GPU agreement check. That is four_stem_hw_agreement.py, which
    reads this file and the CPU one.

Run (from the repo root):
  uv run --with modal python -m scripts.bench.four_stem_gpu_matrix

The optional RoFormer arm (bs-roformer-viperx1296) is measured via
scripts.modal_roformer_spike when --models includes it.

-Claude
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

# Lesson banked the hard way: the CPU sibling of this script wrote its JSON only
# at the end, was killed on cell 15 of 15, and left 14 finished measurements
# alive nowhere but a log. On a BILLED card that would also have been 14 cells
# paid for twice.
CELL_CACHE: Path
DEFAULT_OUT_JSON: Path
GENRE_OUT_JSON: Path
GPU: str
GATE_JSONS: tuple[Path, ...]
REPO_ROOT: Path
TRACKS_DIR: Path

from scripts.bench.four_stem_gpu_matrix_constants import (  # noqa: E402
    DEFAULT_OUT_JSON as DEFAULT_OUT_JSON,
    GATE_JSONS as GATE_JSONS,
    GENRE_OUT_JSON as GENRE_OUT_JSON,
    GPU as GPU,
    REPO_ROOT as REPO_ROOT,
    TRACKS_DIR as TRACKS_DIR,
)

CELL_CACHE = REPO_ROOT / ".tmp/bench/4stem-matrix/cells-gpu.jsonl"

sys.path.insert(0, str(REPO_ROOT / "scripts/bench"))
from four_stem_common import (  # noqa: E402
    MODELS,
    ROFORMER_ARMS,
    ROFORMER_VIPERX_1296,
    STEMS,
    parse_models,
)

from scripts.bench.four_stem_gpu_matrix_farm import (  # noqa: E402
    _import_and_check_farm,
    _reexec_if_wrong_gpu,
)
from scripts.bench.four_stem_gpu_matrix_io import (  # noqa: E402
    _load_cells,
    _load_gated_tracks,
    _load_track_truth,
    _mono_read,
    _persist,
    _si_sdr_db,
)
from scripts.bench.four_stem_gpu_matrix_measure import (  # noqa: E402
    _measure_demucs_matrix,
    _measure_roformer_matrix,
)
from scripts.bench.four_stem_gpu_matrix_payload import (  # noqa: E402
    _GpuMatrixPayloadInputs,
    _assemble_cube,
    _build_payload,
    _print_score_tables,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--models",
        default=None,
        help=f"comma-separated models (default: {','.join(MODELS)})",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="output JSON path (default: four_stem_gpu_matrix.json, or four_stem_genre_matrix.json "
        "when RoFormer is in --models)",
    )
    parser.add_argument("--track", action="append", default=None, help="limit to these track dir names")
    args = parser.parse_args()

    active_models = parse_models(args.models)
    demucs_models = tuple(m for m in active_models if m not in ROFORMER_ARMS)
    wants_roformer = any(m in ROFORMER_ARMS for m in active_models)

    if demucs_models:
        _reexec_if_wrong_gpu()
        farm = _import_and_check_farm(demucs_models)
    else:
        farm = None

    track_filter = set(args.track) if args.track else None
    flags, track_dirs = _load_gated_tracks(track_filter)
    done = _load_cells()
    if done:
        print(f"[resume] {len(done)} cell(s) already measured on {GPU}", flush=True)

    json_out = args.json_out
    if json_out is None:
        json_out = GENRE_OUT_JSON if wants_roformer else DEFAULT_OUT_JSON

    roformer_run_id: str | None = None
    spike: Any | None = None
    if wants_roformer:
        roformer_run_id = f"4stem-genre-{uuid.uuid4().hex[:12]}"
        import scripts.modal_roformer_spike as spike_mod

        spike = spike_mod
        if spike.GPU_KIND != GPU:
            raise SystemExit(
                f"error: RoFormer spike expects {GPU}, got {spike.GPU_KIND} "
                "(scripts.modal_roformer_spike.GPU_KIND)"
            )

    floors: dict[str, dict[str, float]] = {}
    if farm is not None:
        floors = _measure_demucs_matrix(farm, demucs_models, track_dirs, done)
    elif demucs_models:
        raise SystemExit("internal: demucs models requested but farm not loaded")

    if spike is not None:
        assert roformer_run_id is not None
        _measure_roformer_matrix(spike, track_dirs, done, roformer_run_id)
        # Floors from demucs path already cover every track; if RoFormer-only, compute floors.
        if farm is None:
            for track_dir in track_dirs:
                track = track_dir.name
                mix_mono, _ws, truth = _load_track_truth(track_dir)
                floors[track] = {s: _si_sdr_db(truth[s], mix_mono) for s in STEMS}
                del mix_mono, truth
                gc.collect()

    cube, timings, container_s_total = _assemble_cube(track_dirs, done, active_models)
    payload = _build_payload(
        _GpuMatrixPayloadInputs(
            farm=farm,
            spike=spike,
            flags=flags,
            floors=floors,
            cube=cube,
            timings=timings,
            container_s_total=container_s_total,
            active_models=active_models,
            out_path=json_out,
            roformer_run_id=roformer_run_id,
        )
    )
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    _print_score_tables(cube, floors, flags, payload, active_models, json_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())