"""[if] Or-opt gains [then] PLAY IT publishes final traces and pins, [else stop]."""

from __future__ import annotations

from collections.abc import Callable, Collection
from itertools import pairwise

import pytest

from apps.dj_copilot import solver
from apps.dj_copilot.improve import edge_penalty, improve
from apps.dj_copilot.or_opt import or_opt_relocate
from apps.dj_copilot.order_score import score_order
from apps.dj_copilot.set_goal import SetGoal
from apps.dj_copilot.solver import (
    _beam_unpinned,
    _edge_cost_for_improve,
    _rescore_traces_for_order,
    _trace_objective,
    suggest_order,
)
from apps.shared.harmonic import TrackFeature

from .conftest import make_tracks

pytestmark = pytest.mark.requirement("PLAY-02")


def _peak_goal() -> SetGoal:
    return SetGoal(
        duration_min=90,
        peak_at_min=45,
        floor_energy=3,
        ceiling_energy=9,
        close_on_energy=4,
    )


def _incumbent_and_relocation(
    tracks: list[TrackFeature], goal: SetGoal
) -> tuple[list[str], list[str], list[str], Callable[[str, str], float]]:
    """Rebuild beam -> improve -> Or-opt using the real independent passes."""
    beam_order, beam = _beam_unpinned(tracks=tracks, goal=goal)
    improve_cost = _edge_cost_for_improve(tracks, goal, beam_order)
    improved = improve(beam_order, improve_cost).order
    improved_traces, _score_sum = _rescore_traces_for_order(tracks, goal, improved)
    incumbent = improved if _trace_objective(improved_traces) < _trace_objective(beam.traces) - 1e-12 else beam_order
    relocation_cost = _edge_cost_for_improve(tracks, goal, incumbent)
    relocated = or_opt_relocate(incumbent, relocation_cost, (), 300.0)
    return beam_order, incumbent, relocated, relocation_cost


def _objective(tracks: list[TrackFeature], goal: SetGoal, order: list[str]) -> float:
    traces, _score_sum = _rescore_traces_for_order(tracks, goal, order)
    return _trace_objective(traces)


def _numeric(order: list[str]) -> list[int]:
    return [int(stable_id[-5:]) for stable_id in order]


def test_stranded_tail_is_relocated_and_traces_follow_the_public_order() -> None:
    """[if] the beam strands a poor tail [then] Or-opt relocates it, [else stop]."""
    tracks = make_tracks(6, seed=52)
    goal = _peak_goal()
    beam_order, incumbent, relocated, cost = _incumbent_and_relocation(tracks, goal)
    result = suggest_order(tracks=tracks, goal=goal)

    assert _numeric(beam_order) == [2, 3, 5, 4, 0, 1]
    assert _numeric(incumbent) == [0, 4, 5, 3, 2, 1]
    assert _numeric(relocated) == [1, 0, 4, 5, 3, 2]
    assert relocated[0] == incumbent[-1]
    assert relocated[1:] == incumbent[:-1]
    incumbent_static = sum(edge_penalty(cost(a, b)) for a, b in pairwise(incumbent))
    relocated_static = sum(edge_penalty(cost(a, b)) for a, b in pairwise(relocated))
    assert incumbent != beam_order
    assert _objective(tracks, goal, incumbent) < _objective(tracks, goal, beam_order)
    assert relocated_static < incumbent_static
    assert _objective(tracks, goal, relocated) < _objective(tracks, goal, incumbent)
    assert result.order == relocated
    assert _numeric(result.order) == [1, 0, 4, 5, 3, 2]
    assert result.per_step_trace[-1].stable_id == "t-00002"
    assert [trace.stable_id for trace in result.per_step_trace] == result.order
    assert _objective(tracks, goal, result.order) == pytest.approx(1.4785969273)

    repeated = suggest_order(tracks=tracks, goal=goal)
    assert repeated.order == result.order
    assert repeated.per_step_scores == result.per_step_scores
    assert repeated.per_step_trace == result.per_step_trace


def test_adopted_traces_match_public_score_order() -> None:
    """[if] Or-opt is adopted [then] traces equal score_order edge metadata, [else stop]."""
    tracks = make_tracks(6, seed=52)
    goal = _peak_goal()
    result = suggest_order(tracks=tracks, goal=goal)
    by_id = {track.stable_id: track for track in tracks}
    public = score_order([by_id[stable_id] for stable_id in result.order], goal)

    assert [trace.position for trace in result.per_step_trace] == list(range(6))
    assert result.per_step_scores == [trace.score for trace in result.per_step_trace]
    assert result.unscored_edges == public.unscored_edges
    for trace, edge in zip(result.per_step_trace[1:], public.edges, strict=True):
        assert trace.score == edge.score
        assert trace.camelot_distance == edge.camelot_distance
        assert trace.bpm_delta_pct == edge.bpm_delta_pct
        assert trace.transition_hint == edge.transition_hint
        assert trace.unscored == edge.unscored


def test_pinned_positions_and_roles_survive_an_adopted_relocation() -> None:
    """[if] pins are present [then] an adopted move leaves IDs and roles fixed, [else stop]."""
    tracks = make_tracks(12, seed=15)
    goal = SetGoal(
        duration_min=60,
        peak_at_min=24,
        floor_energy=3,
        ceiling_energy=9,
        close_on_energy=4,
        opener_pins=("t-00000",),
        peak_pins=("t-00006",),
        closer_pin="t-00011",
    )
    beam_order, beam = solver._beam_pinned(tracks=tracks, goal=goal)
    locks = solver._locks_from_goal(goal, len(tracks))
    pin_roles = {trace.position: trace.pin_role for trace in beam.traces if trace.pin_role is not None}
    cost = _edge_cost_for_improve(tracks, goal, beam_order)
    improved_order = improve(beam_order, cost, locks=locks).order
    improved_traces, _score_sum = _rescore_traces_for_order(tracks, goal, improved_order, pin_roles=pin_roles)
    incumbent = (
        improved_order if _trace_objective(improved_traces) < _trace_objective(beam.traces) - 1e-12 else beam_order
    )
    relocation_cost = _edge_cost_for_improve(tracks, goal, incumbent)
    relocated = or_opt_relocate(incumbent, relocation_cost, locks.positions, 300.0)
    result = suggest_order(tracks=tracks, goal=goal)

    assert _numeric(beam_order) == [0, 2, 4, 8, 9, 7, 6, 5, 3, 1, 10, 11]
    assert incumbent == beam_order
    assert _numeric(relocated) == [0, 2, 4, 9, 8, 7, 6, 5, 3, 1, 10, 11]
    assert [relocated[position] for position in sorted(locks.positions)] == [
        beam_order[position] for position in sorted(locks.positions)
    ]
    assert relocated[3:5] == [beam_order[4], beam_order[3]]
    assert _objective(tracks, goal, relocated) < _objective(tracks, goal, incumbent)
    incumbent_static = sum(edge_penalty(relocation_cost(a, b)) for a, b in pairwise(incumbent))
    relocated_static = sum(edge_penalty(relocation_cost(a, b)) for a, b in pairwise(relocated))
    assert relocated_static < incumbent_static
    assert result.order == relocated
    assert [result.order[position] for position in sorted(locks.positions)] == [
        beam_order[position] for position in sorted(locks.positions)
    ]
    assert _numeric(result.order) == [0, 2, 4, 9, 8, 7, 6, 5, 3, 1, 10, 11]
    assert [result.order[index] for index in (0, 6, 11)] == [
        "t-00000",
        "t-00006",
        "t-00011",
    ]
    assert [result.per_step_trace[index].pin_role for index in (0, 6, 11)] == [
        "opener",
        "peak",
        "closer",
    ]


def test_locally_optimal_fixture_preserves_beam_order_scores_and_traces() -> None:
    """[if] Or-opt has no gain [then] the existing beam result is unchanged, [else stop]."""
    tracks = make_tracks(20, seed=3)
    goal = _peak_goal()
    beam_order, beam = _beam_unpinned(tracks=tracks, goal=goal)
    _beam_order, incumbent, relocated, _cost = _incumbent_and_relocation(tracks, goal)
    result = suggest_order(tracks=tracks, goal=goal)

    assert incumbent == beam_order
    assert relocated == incumbent
    assert result.order == beam_order
    assert result.per_step_scores == [trace.score for trace in beam.traces]
    assert result.per_step_trace == list(beam.traces)


def test_static_relocation_that_worsens_context_is_rejected() -> None:
    """[if] static cost improves but contextual score rises [then] retain incumbent, [else stop]."""
    tracks = make_tracks(6, seed=6)
    goal = _peak_goal()
    beam_order, incumbent, relocated, cost = _incumbent_and_relocation(tracks, goal)
    result = suggest_order(tracks=tracks, goal=goal)

    assert _numeric(incumbent) == [0, 1, 5, 2, 3, 4]
    assert _numeric(relocated) == [5, 0, 1, 2, 3, 4]
    incumbent_static = sum(edge_penalty(cost(a, b)) for a, b in pairwise(incumbent))
    relocated_static = sum(edge_penalty(cost(a, b)) for a, b in pairwise(relocated))
    assert relocated_static < incumbent_static
    assert _objective(tracks, goal, relocated) > _objective(tracks, goal, incumbent)
    assert result.order == incumbent
    incumbent_traces, _score_sum = _rescore_traces_for_order(tracks, goal, incumbent)
    assert result.per_step_scores == [trace.score for trace in incumbent_traces]
    assert result.per_step_trace == incumbent_traces
    assert result.order != beam_order


def test_or_opt_is_limited_to_sixty_unique_tracks_and_keeps_duplicate_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] playlist size or IDs are ineligible [then] no Or-opt call is made, [else stop]."""
    real_or_opt = or_opt_relocate
    calls: list[tuple[float, frozenset[int]]] = []

    def recording_or_opt(
        order: list[str],
        cost: Callable[[str, str], float],
        fixed_positions: Collection[int],
        budget_ms: float,
    ) -> list[str]:
        calls.append((budget_ms, frozenset(fixed_positions)))
        return real_or_opt(order, cost, fixed_positions, budget_ms)

    monkeypatch.setattr(solver, "or_opt_relocate", recording_or_opt)
    goal = SetGoal(duration_min=90)
    suggest_order(tracks=make_tracks(60, seed=1), goal=goal)
    assert calls == [(300.0, frozenset())]

    calls.clear()
    suggest_order(tracks=make_tracks(61, seed=1), goal=goal)
    assert calls == []

    for track_count in (0, 1, 2):
        suggest_order(tracks=make_tracks(track_count, seed=1), goal=goal)
    assert calls == []

    calls.clear()
    pinned_goal = SetGoal(
        duration_min=60,
        opener_pins=("t-00000",),
        closer_pin="t-00005",
    )
    suggest_order(tracks=make_tracks(6, seed=1), goal=pinned_goal)
    assert calls == [(300.0, frozenset({0, 5}))]

    calls.clear()
    duplicate_tracks = make_tracks(3, seed=1)
    duplicate_tracks[1] = duplicate_tracks[1].__class__(
        duplicate_tracks[0].stable_id,
        duplicate_tracks[1].artist,
        duplicate_tracks[1].bpm,
        duplicate_tracks[1].key_camelot,
        duplicate_tracks[1].energy,
    )
    result = suggest_order(tracks=duplicate_tracks, goal=goal)
    assert len(result.order) == 3
    assert calls == []
