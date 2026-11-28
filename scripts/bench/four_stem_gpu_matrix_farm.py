"""GPU re-exec boundary and farm hydration checks."""

from __future__ import annotations

import os
import sys
from typing import Any

from scripts.bench.four_stem_gpu_matrix_constants import GPU


def _reexec_if_wrong_gpu() -> None:
    # Same re-exec reason as the farm and tier_throughput: gpu= is resolved when
    # modal_vocal_farm is IMPORTED, so the card has to be in the environment
    # before that import or the run is attributed to the wrong silicon.
    if os.environ.get("MDT_FARM_GPU") != GPU:
        argv = [sys.executable, "-m", "scripts.bench.four_stem_gpu_matrix", *sys.argv[1:]]
        os.execve(sys.executable, argv, dict(os.environ, MDT_FARM_GPU=GPU))


def _import_and_check_farm(active_demucs_models: tuple[str, ...]) -> Any:
    import modal  # noqa: F401  (proves the dep before any GPU spend)

    import scripts.modal_vocal_farm as farm

    if farm.GPU_KIND != GPU:
        raise SystemExit(
            f"error: asked for {GPU}, farm hydrated on {farm.GPU_KIND}. The "
            "re-exec did not take; refusing to attribute a measurement to the "
            "wrong card."
        )
    for model in active_demucs_models:
        if model not in farm.BAKED_MODELS:
            raise SystemExit(
                f"error: {model} is not baked into the farm image, so its cold "
                "weight download would be billed to this measurement."
            )
    farm._assert_contract_matches()
    return farm
