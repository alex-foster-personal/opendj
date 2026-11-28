# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Render private-path-redacted from the measured JSON only.

THE ONLY WRITER of that document. Every number in it is read out of
scripts/bench/four_stem_gpu_matrix.json, four_stem_hw_agreement.json,
ladder_4stem_all.json and tier_throughput.json. Nothing is retyped, because a
figure a human copied between a JSON and a markdown table is exactly how this
project's round-1 error travelled into production source.

The reproduction section is not decoration. The new matrix re-measures the same
(track, model, stem) cells the committed n=1 artifact already holds, so if the
two disagree the whole run is void and the document says that instead of
reporting a verdict.

Run:
  uv run scripts/bench/four_stem_verdict_report.py

-Claude
"""

from __future__ import annotations

import sys
from pathlib import Path

_BENCH_DIR = Path(__file__).resolve().parent
if str(_BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(_BENCH_DIR))

from four_stem_verdict_constants import (
    COST_AUDIO_HOURS,
    FARM_PY,
    GPU_JSON,
    HW_JSON,
    LADDER_ARMS,
    LADDER_JSON,
    OUT_MD,
    REPO_ROOT,
    SHORT,
    STEMS,
    THROUGHPUT_JSON,
    TIER_OF,
)
from four_stem_verdict_data import (
    _ReportData,
    _load_report_data,
)
from four_stem_verdict_render import (
    _render_bass_section,
    _render_cost_section,
    _render_hardware_section,
    _render_header,
    _render_integrity_section,
    _render_per_stem_section,
    _render_recommendation_section,
    _render_rejected_options,
    _render_switch_case,
    _render_three_stem_section,
    _render_unmeasured_section,
)
from four_stem_verdict_tables import (
    deltas_table,
    h100_usd_per_s,
    reproduction,
    scores_table,
    sgn,
    table,
)

__all__ = [
    "COST_AUDIO_HOURS",
    "FARM_PY",
    "GPU_JSON",
    "HW_JSON",
    "LADDER_ARMS",
    "LADDER_JSON",
    "OUT_MD",
    "REPO_ROOT",
    "SHORT",
    "STEMS",
    "THROUGHPUT_JSON",
    "TIER_OF",
    "_ReportData",
    "_load_report_data",
    "_print_summary",
    "_render_bass_section",
    "_render_cost_section",
    "_render_hardware_section",
    "_render_header",
    "_render_integrity_section",
    "_render_per_stem_section",
    "_render_recommendation_section",
    "_render_rejected_options",
    "_render_switch_case",
    "_render_three_stem_section",
    "_render_unmeasured_section",
    "_write_report",
    "deltas_table",
    "h100_usd_per_s",
    "main",
    "reproduction",
    "scores_table",
    "sgn",
    "table",
]


def _write_report(lines: list[str]) -> Path:
    OUT_MD.parent.mkdir(parents=True, exist_ok=True)
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[OK] wrote {OUT_MD.relative_to(REPO_ROOT)}")
    return OUT_MD


def _print_summary(data: _ReportData) -> None:
    repro_n = data.repro_n
    repro_bad = data.repro_bad
    hw = data.hw
    models = data.models
    default = data.default
    deltas = data.deltas
    print(f"reproduction: {repro_n - repro_bad}/{repro_n} within tolerance")
    print(
        f"hardware: {hw['cells_compared'] - hw['n_disagreements']}/{hw['cells_compared']} "
        f"cells agree, worst {hw['max_abs_gpu_minus_cpu_db']} dB"
    )
    for stem in STEMS:
        for model in models:
            if model == default:
                continue
            row = deltas[(model, stem)]
            print(
                f"  {stem:7s} {model:12s}: mean {row['mean_delta_db']:+.3f} dB "
                f"n={row['n_gated']} wins={row['tracks_favouring_challenger']}"
                f"{'  BEATS BAR' if row['beats_audibility_bar'] else ''}"
            )


def main() -> None:
    data = _load_report_data()
    out: list[str] = []
    for block in (
        _render_header(data),
        _render_integrity_section(data),
        _render_hardware_section(data),
        _render_per_stem_section(data),
        _render_bass_section(data),
        _render_three_stem_section(data),
        _render_cost_section(data),
        _render_recommendation_section(data),
        _render_unmeasured_section(data),
    ):
        out.extend(block)
    _write_report(out)
    _print_summary(data)


if __name__ == "__main__":
    main()
