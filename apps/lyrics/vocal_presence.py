"""Stem vocal-coverage -> the no-lyrics verdict. THE canonical thresholds.

Coverage = the share of a track's duration the SEPARATED VOCAL STEM carries
energy, computed by scripts/vocal_region_worker.py's pure maths (RMS ratio
envelope, hysteresis ON 0.10 / OFF 0.05, merge + min-length) - the same
pipeline behind the library vocal-cache, so this module never re-derives it,
it only bands the number.

WHY THE BANDS ARE WHERE THEY ARE (novox round 0, Fri 28 Aug 2026; full log in
private-path-redacted):
- Calibrated on 373 electronic-tagged MTG-Jamendo tracks with unanimous
  3-annotator voice/instrumental labels, artist-grouped 60/40. Held-out AUC
  of coverage as an instrumental score: 0.970.
- NO_LYRICS_MAX_COVERAGE 12.5 is the largest threshold that loses NONE of
  the maintainer's ear-verified vocal tracks across BOTH calibration corpora
  (fixtures/novox-ear-r0.json, 33 blind MTG-Jamendo ratings;
  fixtures/novox-ear-r1.json, 28 blind ratings on his own crate). Pooled, it
  auto-stamps 33 of 39 instrumentals (85% recall) and loses 0 of 22 vocal
  tracks. 13.0% would lose one. Held-out against the MTG labels it scores
  precision 0.983 / recall 0.744.
- The cost asymmetry is the whole reason the band is conservative: a false
  no-lyrics call silently disables karaoke on a real vocal track and nobody
  ever sees what vanished, while a false vocal call merely leaves work for
  the other evidence channels. So the threshold is chosen for zero
  ear-false-positives, never for max F1 (which sat at 34% coverage and would
  have silently dropped ~12% of real vocal tracks).
- Round 1 (his own crate) separates CLEANLY: everything at or below 14.0%
  coverage is instrumental to his ear, everything at or above 14.4% is vocal,
  with no interleaving. That corpus alone would permit 14.0; round 0's lowest
  ear-vocal track at 13.0% is the binding constraint, which is what holds the
  shipped value at 12.5. The margin is therefore thin BY EVIDENCE, not by
  caution - test_shipped_threshold_is_the_largest_that_loses_nothing pins
  both directions.

SPARSE_MAX_COVERAGE 25.0 is not a verdict, it is the "needs other evidence"
ceiling: between the two thresholds sit the sparse-chant and vocal-chop
tracks where ASR word counts, licensed instrumental declarations and ears
decide. Above it, treat the track as vocal. Round 1 validates both ends of
that band on his own music: 12.5-25% held 2 instrumental and 5 vocal tracks
(genuinely mixed, as a needs-evidence band should be), while everything above
25% was vocal, 12 for 12.
"""

from __future__ import annotations

from typing import Literal

NO_LYRICS_MAX_COVERAGE: float = 12.5
SPARSE_MAX_COVERAGE: float = 25.0

CoverageVerdict = Literal["no-lyrics", "sparse", "vocal"]


def coverage_verdict(coverage_pct: float) -> CoverageVerdict:
    """Band one track's stem vocal coverage.

    'no-lyrics'  confident enough to disable karaoke and skip lyric fetching.
    'sparse'     ambiguous: chants, chops, one-line hooks. Other evidence
                 (ASR word count, licensed instrumental flag, ears) decides;
                 never silently dropped.
    'vocal'      treat as a lyrics track.
    """
    if not 0.0 <= coverage_pct <= 100.0:
        raise ValueError(f"coverage_pct out of range: {coverage_pct}")
    if coverage_pct <= NO_LYRICS_MAX_COVERAGE:
        return "no-lyrics"
    elif coverage_pct <= SPARSE_MAX_COVERAGE:  # noqa: RET505 - explicit elif is house style
        return "sparse"
    else:
        return "vocal"
