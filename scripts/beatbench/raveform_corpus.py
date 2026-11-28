"""Read the Raveform 1,423-track structure subset and prove which fixtures ran.

This half of the Raveform bench does no scoring. It answers WHAT was measured
and by WHICH analyzer, with the same digest and shard guards as GTZAN
(`corpus_common`). Nothing here imports `mir_eval` or `numpy`.

Human beat and downbeat truth lives in `structures/beats/<TRACK_KEY>.beat.csv`
(time, downbeat position in bar, section). Pairs manifests point at user-sourced
audio plus those CSV files; see `private-path-redacted`.
"""

from __future__ import annotations

import csv
from pathlib import Path

from scripts.beatbench.corpus_common import (
    NULLABLE_PROVENANCE_KEYS,
    PROVENANCE_KEYS,
    digest_inputs_for,
    fixtures_digest,
    load_results,
)

__all__ = [
    "NULLABLE_PROVENANCE_KEYS",
    "PROVENANCE_KEYS",
    "digest_inputs_for",
    "fixtures_digest",
    "load_annotation",
    "load_results",
]


def load_annotation(path: Path) -> tuple[list[float], list[float]]:
    """`(beat times, downbeat times)` from a Raveform structure `.beat.csv`.

    Schema: `time,downbeat,section` with downbeat position `1` marking the bar
    downbeat (Raveform dataset guide, TISMIR 2026).
    """
    beats: list[float] = []
    downbeats: list[float] = []
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            t = float(row["time"])
            beats.append(t)
            if int(row["downbeat"]) == 1:
                downbeats.append(t)
    return beats, downbeats
