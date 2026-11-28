"""Read the GTZAN corpus and the runner shards, and prove they are the same ones.

This half of the GTZAN bench does no scoring. It answers a prior question: WHAT
was measured, and by WHICH analyzer. Every guard in here exists because an
artifact that cannot answer those two questions is presented as canonical human
ground truth while being unable to show it (three Codex P1 BLOCKINGs on PR
#1660, all of the same shape).

It is separate from `score_gtzan.py` for a reason that predates the file split:
`mir_eval` is a bench-only dependency absent from the repo venv, so anything
sharing a module with the scoring functions was unimportable in the test lane.
That is how the merge and provenance guards below came to carry two
benchmark-integrity checks with no test at all. Nothing here imports `mir_eval`
or `numpy`, so `private-path-redacted` exercises the real
code rather than skipping it, and a skip is never mistaken for a pass.

Digest and shard merge live in `corpus_common` so Raveform reuses them without
forking (issue #11354).
"""

from __future__ import annotations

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
    """`(beat times, downbeat times)` from a GTZAN-Rhythm `.beats` file.

    Format is `<seconds>\\t<position in bar>` per line, position 1 being the
    downbeat.
    """
    beats: list[float] = []
    downbeats: list[float] = []
    for raw_line in path.read_text().splitlines():
        parts = raw_line.split()
        if not parts:
            continue
        t = float(parts[0])
        beats.append(t)
        if len(parts) > 1 and parts[1] == "1":
            downbeats.append(t)
    return beats, downbeats
