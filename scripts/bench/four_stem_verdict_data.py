"""Load measured JSON into a frozen report bundle."""

from __future__ import annotations

import json
import statistics
from dataclasses import dataclass

from four_stem_verdict_constants import (
    COST_AUDIO_HOURS,
    GPU_JSON,
    HW_JSON,
    THROUGHPUT_JSON,
)
from four_stem_verdict_tables import h100_usd_per_s, reproduction


@dataclass(frozen=True)
class _ReportData:
    gpu: dict
    hw: dict
    throughput: dict
    deltas: dict
    bar: float
    models: list[str]
    default: str
    n: int
    usd_s: float
    sep: dict
    cost: dict
    repro_table: str
    repro_n: int
    repro_bad: int
    bass_ht: dict
    bass_ft: dict
    voc_ft: dict
    oth_ft: dict
    drm_ft: dict


def _load_report_data() -> _ReportData:
    gpu = json.loads(GPU_JSON.read_text())
    hw = json.loads(HW_JSON.read_text())
    throughput = {m["tier_key"]: m for m in json.loads(THROUGHPUT_JSON.read_text())["measurements"]}
    deltas = {(r["model"], r["stem"]): r for r in gpu["paired_deltas_vs_default"]}
    bar = gpu["audibility_bar_db"]
    models = gpu["models"]
    default = gpu["default_model"]
    n = gpu["n_tracks"]
    usd_s = h100_usd_per_s()

    sep = {m: statistics.median(t["gpu_s_per_audio_minute"] for t in gpu["timings"] if t["model"] == m) for m in models}
    cost = {m: sep[m] * COST_AUDIO_HOURS * 60 * usd_s for m in models}

    repro_table, repro_n, repro_bad = reproduction(gpu)
    bass_ht = deltas[("htdemucs", "bass")]
    bass_ft = deltas[("htdemucs_ft", "bass")]
    voc_ft = deltas[("htdemucs_ft", "vocals")]
    oth_ft = deltas[("htdemucs_ft", "other")]
    drm_ft = deltas[("htdemucs_ft", "drums")]

    return _ReportData(
        gpu=gpu,
        hw=hw,
        throughput=throughput,
        deltas=deltas,
        bar=bar,
        models=models,
        default=default,
        n=n,
        usd_s=usd_s,
        sep=sep,
        cost=cost,
        repro_table=repro_table,
        repro_n=repro_n,
        repro_bad=repro_bad,
        bass_ht=bass_ht,
        bass_ft=bass_ft,
        voc_ft=voc_ft,
        oth_ft=oth_ft,
        drm_ft=drm_ft,
    )
