"""PLAY IT suggest_order improvement pass lowers end-junk on synthetics (#15315).

[if] beam-only order piles abrupt edges at the set tail [then] improve brings ratio to 1.5, [else stop].
"""

from __future__ import annotations

import pytest

from apps.dj_copilot.improve import edge_penalty, improve
from apps.dj_copilot.order_score import ABRUPT_EDGE_SCORE, EdgeScore, score_order
from apps.dj_copilot.pinning import assign_peak_pin_slots
from apps.dj_copilot.set_goal import SetGoal
from apps.dj_copilot.solver import (
    _beam_unpinned,
    _edge_cost_for_improve,
    _rescore_traces_for_order,
    suggest_order,
)
from apps.shared.harmonic import TrackFeature

from .conftest import make_tracks

pytestmark = pytest.mark.requirement("TRANSAI-16038")

_SYNTHETIC_ROWS: tuple[tuple[str, int, str], ...] = (
    ("pl0-t00", 130, "8A"),
    ("pl0-t01", 126, "5B"),
    ("pl0-t02", 132, "11B"),
    ("pl0-t03", 126, "2A"),
    ("pl0-t04", 128, "7B"),
    ("pl0-t05", 124, "5B"),
    ("pl0-t06", 122, "12A"),
    ("pl0-t07", 122, "8B"),
    ("pl0-t08", 160, "12A"),
    ("pl0-t09", 90, "7B"),
    ("pl0-t10", 122, "12A"),
    ("pl0-t11", 120, "8B"),
    ("pl0-t12", 170, "3B"),
    ("pl0-t13", 132, "5B"),
    ("pl0-t14", 120, "3B"),
    ("pl0-t15", 130, "3B"),
    ("pl0-t16", 160, "1A"),
    ("pl0-t17", 90, "2A"),
)

_PLAYLIST_4: tuple[tuple[str, int, str], ...] = (
    ("pl4-t00", 126, "8B"),
    ("pl4-t01", 85, "11B"),
    ("pl4-t02", 132, "9A"),
    ("pl4-t03", 120, "8B"),
    ("pl4-t04", 118, "11B"),
    ("pl4-t05", 90, "12A"),
    ("pl4-t06", 118, "1A"),
    ("pl4-t07", 90, "5B"),
    ("pl4-t08", 128, "12A"),
    ("pl4-t09", 122, "8B"),
    ("pl4-t10", 126, "1A"),
    ("pl4-t11", 118, "12A"),
    ("pl4-t12", 126, "1A"),
    ("pl4-t13", 122, "12A"),
)

_PLAYLIST_11: tuple[tuple[str, int, str], ...] = (
    ("pl11-t00", 90, "2A"),
    ("pl11-t01", 132, "5B"),
    ("pl11-t02", 160, "1A"),
    ("pl11-t03", 122, "5B"),
    ("pl11-t04", 132, "7B"),
    ("pl11-t05", 122, "8B"),
    ("pl11-t06", 132, "12A"),
    ("pl11-t07", 122, "8B"),
    ("pl11-t08", 90, "8A"),
    ("pl11-t09", 160, "11B"),
    ("pl11-t10", 132, "7B"),
    ("pl11-t11", 170, "9A"),
    ("pl11-t12", 160, "8A"),
    ("pl11-t13", 90, "8B"),
    ("pl11-t14", 118, "8A"),
    ("pl11-t15", 124, "1A"),
    ("pl11-t16", 160, "8A"),
    ("pl11-t17", 132, "3B"),
)

_PLAYLIST_17: tuple[tuple[str, int, str], ...] = (
    ("pl17-t00", 130, "12A"),
    ("pl17-t01", 128, "12A"),
    ("pl17-t02", 122, "5B"),
    ("pl17-t03", 170, "12A"),
    ("pl17-t04", 120, "8A"),
    ("pl17-t05", 124, "11B"),
    ("pl17-t06", 85, "11B"),
    ("pl17-t07", 126, "5B"),
    ("pl17-t08", 128, "11B"),
    ("pl17-t09", 122, "5B"),
    ("pl17-t10", 118, "9A"),
    ("pl17-t11", 124, "9A"),
    ("pl17-t12", 85, "5B"),
    ("pl17-t13", 90, "1A"),
    ("pl17-t14", 128, "5B"),
    ("pl17-t15", 120, "8B"),
    ("pl17-t16", 126, "11B"),
    ("pl17-t17", 120, "5B"),
    ("pl17-t18", 132, "7B"),
    ("pl17-t19", 122, "11B"),
)

_PLAYLIST_30: tuple[tuple[str, int, str], ...] = (
    ("pl30-t00", 126, "7B"),
    ("pl30-t01", 118, "7B"),
    ("pl30-t02", 170, "1A"),
    ("pl30-t03", 126, "8A"),
    ("pl30-t04", 130, "11B"),
    ("pl30-t05", 170, "9A"),
    ("pl30-t06", 120, "2A"),
    ("pl30-t07", 118, "5B"),
    ("pl30-t08", 124, "8A"),
    ("pl30-t09", 120, "9A"),
    ("pl30-t10", 160, "5B"),
    ("pl30-t11", 130, "3B"),
    ("pl30-t12", 90, "8B"),
    ("pl30-t13", 130, "8A"),
    ("pl30-t14", 124, "7B"),
    ("pl30-t15", 170, "12A"),
    ("pl30-t16", 130, "7B"),
    ("pl30-t17", 120, "12A"),
    ("pl30-t18", 170, "5B"),
    ("pl30-t19", 120, "7B"),
)

_FIXTURES: tuple[tuple[tuple[tuple[str, int, str], ...], SetGoal], ...] = (
    (_SYNTHETIC_ROWS, SetGoal(duration_min=60)),
    (_PLAYLIST_4, SetGoal(duration_min=56)),
    (_PLAYLIST_11, SetGoal(duration_min=60)),
    (_PLAYLIST_17, SetGoal(duration_min=80)),
    (_PLAYLIST_30, SetGoal(duration_min=80)),
)


def _tracks(rows: tuple[tuple[str, int, str], ...]) -> list[TrackFeature]:
    return [
        TrackFeature(stable_id=sid, artist=None, bpm=float(bpm), key_camelot=key, energy=None) for sid, bpm, key in rows
    ]


def _ordered_features(tracks: list[TrackFeature], order: list[str]) -> list[TrackFeature]:
    by_id = {t.stable_id: t for t in tracks}
    return [by_id[sid] for sid in order]


def _end_junk_ratio(edges: list[EdgeScore]) -> float:
    n = len(edges)
    if n == 0:
        return 0.0
    start = int(0.2 * n)
    end = int(0.8 * n)

    def abrupt_rate(lo: int, hi: int) -> float:
        segment = edges[lo:hi]
        if not segment:
            return 0.0
        abrupt = sum(1 for edge in segment if edge.score < ABRUPT_EDGE_SCORE)
        return abrupt / len(segment)

    middle = abrupt_rate(start, end)
    tail = abrupt_rate(end, n)
    if middle == 0.0:
        middle = 1e-9
    return tail / middle


def _trace_objective(scores: list[float]) -> float:
    return sum(edge_penalty(1.0 - score) for score in scores[1:])


@pytest.mark.parametrize("rows,goal", _FIXTURES, ids=["pl0", "pl4", "pl11", "pl17", "pl30"])
def test_end_junk_ratio_after_improve(
    rows: tuple[tuple[str, int, str], ...],
    goal: SetGoal,
    record_property: pytest.RecordProperty,
) -> None:
    """[if] beam-only order piles abrupt edges at the set tail [then] improve brings ratio to 1.5, [else stop]."""
    tracks = _tracks(rows)
    beam_order, _ = _beam_unpinned(tracks=tracks, goal=goal)
    improved = suggest_order(tracks=tracks, goal=goal)
    beam_ratio = _end_junk_ratio(score_order(_ordered_features(tracks, beam_order), goal).edges)
    improved_ratio = _end_junk_ratio(score_order(_ordered_features(tracks, improved.order), goal).edges)
    record_property("beam_end_junk_ratio", round(beam_ratio, 4))
    record_property("improved_end_junk_ratio", round(improved_ratio, 4))
    assert beam_ratio > 1.5
    assert improved_ratio <= 1.5
    assert improved_ratio <= beam_ratio
    assert improved.order != beam_order
    assert _trace_objective(improved.per_step_scores) < _trace_objective(
        [trace.score for trace in _beam_unpinned(tracks=tracks, goal=goal)[1].traces]
    )


def test_contextual_objective_rejects_static_only_improvement() -> None:
    """[if] static proposal worsens context [then] suggest_order keeps beam metadata, [else stop]."""
    tracks = make_tracks(20, seed=3)
    goal = SetGoal(
        duration_min=90,
        peak_at_min=45,
        floor_energy=3,
        ceiling_energy=9,
        close_on_energy=4,
    )
    beam_order, beam = _beam_unpinned(tracks=tracks, goal=goal)
    proposal = improve(beam_order, _edge_cost_for_improve(tracks, goal, beam_order))
    proposal_traces, _ = _rescore_traces_for_order(tracks, goal, proposal.order)

    assert proposal.j_after < proposal.j_before
    assert _trace_objective([trace.score for trace in proposal_traces]) > _trace_objective(
        [trace.score for trace in beam.traces]
    )

    result = suggest_order(tracks=tracks, goal=goal)
    assert result.order == beam_order
    assert result.per_step_scores == [trace.score for trace in beam.traces]
    assert result.per_step_trace == list(beam.traces)


def test_no_gain_keeps_beam_metadata() -> None:
    """[if] improve finds no gain [then] suggest_order keeps beam metadata, [else stop]."""
    tracks = make_tracks(2, seed=3)
    goal = SetGoal(duration_min=30)
    beam_order, beam = _beam_unpinned(tracks=tracks, goal=goal)
    result = suggest_order(tracks=tracks, goal=goal)

    assert result.order == beam_order
    assert result.per_step_scores == [trace.score for trace in beam.traces]
    assert result.per_step_trace == list(beam.traces)


def test_suggest_order_two_runs_identical() -> None:
    """[if] suggest_order runs twice on the same fixture [then] order and step scores match, [else stop]."""
    tracks = _tracks(_SYNTHETIC_ROWS)
    goal = SetGoal(duration_min=60)
    first = suggest_order(tracks=tracks, goal=goal)
    second = suggest_order(tracks=tracks, goal=goal)
    assert first.order == second.order
    assert first.per_step_scores == second.per_step_scores


def test_pinned_set_still_honors_pins_after_improve() -> None:
    """[if] a pinned set runs through suggest_order [then] opener peak and closer pins hold, [else stop]."""
    tracks = make_tracks(15, seed=3)
    peak_ids = (tracks[6].stable_id, tracks[7].stable_id, tracks[8].stable_id)
    goal = SetGoal(
        duration_min=60,
        peak_at_min=30,
        peak_pins=peak_ids,
        opener_pins=(tracks[0].stable_id, tracks[1].stable_id, tracks[2].stable_id),
        closer_pin=tracks[14].stable_id,
    )
    result = suggest_order(tracks=tracks, goal=goal)
    peak_slots = set(assign_peak_pin_slots(goal, len(tracks)).keys())
    assert result.order[0] in goal.opener_pins
    assert result.order[-1] == goal.closer_pin
    for slot, stable_id in enumerate(result.order):
        if stable_id in peak_ids:
            assert slot in peak_slots
