"""[if] the joint tempo-and-key boundary report ships [then] each boundary is scored per side, [else stop]."""

from __future__ import annotations

from dataclasses import fields

import pytest

from apps.analysis_beatgrid.joint_boundary import (
    JointBoundary,
    JointMaps,
    JointReport,
    joint_boundaries,
    joint_report,
)
from apps.analysis_beatgrid.segment_score import PiecewiseMap, ValueSegment
from apps.analysis_key.giantsteps_scoring import BarGrid

pytestmark = pytest.mark.requirement("SEGMENTS-15458")

DURATION_S = 100.0


def _grid() -> BarGrid:
    """50 bars of 2 s (120 BPM, 4/4)."""
    return BarGrid(starts=tuple(i * 2.0 for i in range(50)), ends=tuple((i + 1) * 2.0 for i in range(50)))


def _map(*steps: tuple[float, object]) -> PiecewiseMap:
    """Steps of (start_s, value); the first starts at 0 and the last runs to the end."""
    ends = [start for start, _ in steps[1:]] + [DURATION_S]
    return PiecewiseMap(DURATION_S, tuple(ValueSegment(s, e, v) for (s, v), e in zip(steps, ends, strict=True)))


def test_tempo_change_without_key_change_is_one_tempo_boundary():
    """[if] tempo changes and key does not [then] one tempo boundary has bpm on each side and no key split, [else stop]."""
    got = joint_boundaries(_map((0.0, 120.0), (32.0, 128.0)), _map((0.0, "8A")), _grid())
    assert got == (JointBoundary(32.0, "tempo", bpm_before=120.0, bpm_after=128.0),)
    assert got[0].key_before is None and got[0].key_after is None


def test_key_change_at_a_tempo_candidate_is_one_both_boundary():
    """[if] key changes within 1 bar of a tempo change [then] one both boundary carries key and bpm per side, [else stop]."""
    tempo = _map((0.0, 120.0), (32.0, 128.0))
    key = _map((0.0, "8A"), (33.0, "9A"), (70.0, "10A"))
    got = joint_boundaries(tempo, key, _grid())
    assert got == (
        JointBoundary(32.0, "both", bpm_before=120.0, bpm_after=128.0, key_before="8A", key_after="9A"),
        JointBoundary(70.0, "key", key_before="9A", key_after="10A"),
    )


@pytest.mark.parametrize(
    ("detected_at_s", "detected_after", "hit"),
    [(33.0, 128.0, True), (30.5, 128.0, True), (36.0, 128.0, False), (33.0, 126.0, False)],
)
def test_boundary_hit_needs_one_bar_and_matching_sides(detected_at_s: float, detected_after: float, hit: bool):
    """[if] a detected boundary is within 1 bar with matching side values [then] it hits, 2 bars off or wrong bpm misses, [else stop]."""
    key = _map((0.0, "8A"))
    truth = JointMaps(_map((0.0, 120.0), (32.0, 128.0)), key)
    detected = JointMaps(_map((0.0, 120.0), (detected_at_s, detected_after)), key)
    report = joint_report(truth, detected, _grid())
    assert len(report.boundaries) == 1
    assert report.boundaries[0].hit is hit


def test_report_keeps_coverage_and_phase_as_two_fields():
    """[if] the joint report is built [then] coverage and phase stay two fields per map, never one blended score, [else stop]."""
    key = _map((0.0, "8A"))
    truth = JointMaps(_map((0.0, 120.0), (32.0, 128.0)), key)
    detected = JointMaps(_map((0.0, 120.0), (36.0, 128.0)), key)
    report = joint_report(truth, detected, _grid())
    assert {f.name for f in fields(JointReport)} == {"boundaries", "tempo", "key"}
    assert report.tempo.coverage == pytest.approx(0.96)
    assert report.tempo.phase == pytest.approx(0.0)
    assert report.key.coverage == pytest.approx(1.0)
    assert report.key.phase == pytest.approx(1.0)
