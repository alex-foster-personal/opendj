# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Turn scripts/bench/model_shootout.json into the human verdict.

Separated from the Modal runner on purpose: the GPU work is expensive and the
analysis is not, so the report can be re-cut (new rankings, new flags) without
re-separating a single track. Reads the JSON, writes MODEL-SHOOTOUT.md, and
prints the same tables to stdout.

What it decides, and how:
  consistency  per-track winners are counted. A model that wins one track and
               places mid-field elsewhere was an outlier, not a champion.
  ranking      by MEDIAN SI-SDR, with min/max carried alongside, because a mean
               hides the case where a model is excellent twice and broken once.
  cost         median separate_s per model, and dB per second, so a 4x compute
               model has to show 4x-worthy quality to justify itself.
  provenance   MUSDB18-HQ test scores are INVALID for any model that trained on
               the MUSDB test set. demucs ships two such models (mdx_extra and
               its quantized twin), so the headline ranking is taken from the
               uncontaminated subset and the contaminated pair is reported
               separately as evidence of the leak, never as a recommendation.
  honesty      the under-separation check. SI-SDR rewards an estimate that keeps
               the vocal undistorted even when accompaniment is still audible
               underneath, so a model can climb it by refusing to separate hard.
               A model is FLAGGED when it ranks materially better on SI-SDR than
               on SIR (accompaniment suppression) while also correlating with the
               mixture more than its peers do. Both conditions must hold: SIR
               alone punishes gentle-but-clean models unfairly.

Requirements (mini-PRD):
  ✔︎ ✅ every table cell traces to a value in the JSON; a missing (track, model)
    cell renders as "fail" and is excluded from that model's statistics.
    [if] a model errored on every track [then] it is listed as failed, not ranked
  ✔︎ ✅ the under-separation verdict prints its evidence (SI-SDR rank, SIR rank,
    corr_mixture) whether or not anything is flagged.
    [if] no model is flagged [then] the section says so explicitly, with numbers
  ✔︎ ✅ no banned Unicode dash characters reach the markdown.

Run:
  uv run scripts/bench/shootout_report.py

-Claude
"""

from __future__ import annotations

import json

from shootout_report_build import (  # noqa: F401  # re-exported for tests/scripts
    _collect_report_facts,
    _leak_sizing_section,
    _tail_sections,
    build_report,
)
from shootout_report_constants import _IN_JSON, _MIN_TRACKS_FOR_RANKING, _OUT_MD  # noqa: F401
from shootout_report_decision import _underpowered, _underpowered_banner  # noqa: F401
from shootout_report_model import ModelStats, _collect  # noqa: F401  # public entry


def main() -> None:
    if not _IN_JSON.is_file():
        raise RuntimeError(f"missing input: {_IN_JSON} (run run_shootout_cuda.py)")
    manifest = json.loads(_IN_JSON.read_text(encoding="utf-8"))
    report = build_report(manifest)
    for dash in ("—", "–"):
        if dash in report:
            raise RuntimeError(f"report contains a banned dash character: {dash!r}")
    _OUT_MD.write_text(report, encoding="utf-8")
    print(report)
    print(f"\n[OK] wrote {_OUT_MD}")


if __name__ == "__main__":
    main()
