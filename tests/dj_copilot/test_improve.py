"""PLAY IT improvement pass: Or-opt and 2-opt over J, checked against Held-Karp (#15314)."""

from __future__ import annotations

import pytest

from apps.dj_copilot.improve import CFG, Locks, edge_penalty, improve, objective
from apps.dj_copilot.oracle import held_karp
from apps.dj_copilot.set_goal import SetGoal
from apps.dj_copilot.solver import _beam_unpinned, _score_candidate_inline
from apps.shared.harmonic import TrackFeature


def _matrix(costs: dict[tuple[str, str], float], default: float = 0.9):
    return lambda a, b: costs.get((a, b), default)


def test_or_opt_moves_one_track_with_its_direction_kept() -> None:
    cost = _matrix({("a", "b"): 0.1, ("b", "c"): 0.1, ("c", "d"): 0.1})
    result = improve(["a", "c", "b", "d"], cost)
    assert result.order == ["a", "b", "c", "d"]
    assert result.j_after < result.j_before
    assert result.j_before == pytest.approx(objective(["a", "c", "b", "d"], cost))
    assert result.j_after == pytest.approx(objective(result.order, cost))


def test_two_opt_recosts_the_reversed_segment_on_an_asymmetric_path() -> None:
    # The cheap edges run d->c->b; a forward-only (symmetric) delta would miss the reversal.
    cost = _matrix({("a", "d"): 0.1, ("d", "c"): 0.1, ("c", "b"): 0.1, ("b", "e"): 0.1})
    result = improve(["a", "b", "c", "d", "e"], cost)
    assert result.order == ["a", "d", "c", "b", "e"]
    assert result.j_after == pytest.approx(4 * edge_penalty(0.1))


def test_pinned_positions_and_locked_adjacencies_never_move() -> None:
    cost = _matrix({("a", "b"): 0.1, ("b", "c"): 0.1, ("c", "d"): 0.1, ("d", "e"): 0.1})
    locks = Locks(positions=frozenset({0, 4}), adjacencies=frozenset({("c", "b")}))
    result = improve(["e", "c", "b", "a", "d"], cost, locks)
    assert result.order[0] == "e"
    assert result.order[4] == "d"
    assert result.order.index("b") == result.order.index("c") + 1
    assert result.j_after <= result.j_before
    with pytest.raises(ValueError, match="breaks a lock"):
        improve(["a", "b", "c"], cost, Locks(adjacencies=frozenset({("c", "a")})))


def test_a_zero_budget_returns_the_input_order() -> None:
    cost = _matrix({("a", "b"): 0.1, ("b", "c"): 0.1})
    result = improve(["c", "a", "b"], cost, budget_ms=0.0)
    assert result.order == ["c", "a", "b"]
    assert result.j_after == result.j_before
    assert CFG.budget_ms == 300.0


def test_even_steps_beat_a_lower_sum_that_hides_one_cliff() -> None:
    assert (CFG.tau, CFG.mu) == (0.5, 4.0)
    assert objective(["x", "y", "z"], _matrix({("x", "y"): 0.5, ("y", "z"): 0.5})) == pytest.approx(1.0)
    # a->b->c costs 0.1 + 0.8 = 0.9 (one cliff); a->c->b costs 0.5 + 0.5 = 1.0 (even steps).
    cost = _matrix({("a", "b"): 0.1, ("b", "c"): 0.8, ("a", "c"): 0.5, ("c", "b"): 0.5})
    assert objective(["a", "b", "c"], cost) == pytest.approx(0.9 + 4 * 0.3**2)
    result = improve(["a", "b", "c"], cost, Locks(positions=frozenset({0})))
    assert result.order == ["a", "c", "b"]
    assert result.j_after < result.j_before


def _tracks() -> list[TrackFeature]:
    """Twelve tracks with tempo and key only, so the beam's edge score is exactly 1 - c(e)."""
    bpms = [118, 131, 124, 126, 120, 133, 122, 128, 125, 130, 119, 127]
    keys = ["8A", "3B", "9A", "11B", "8B", "5A", "10A", "2A", "7A", "12B", "6A", "4B"]
    return [
        TrackFeature(stable_id=f"t{i:02d}", artist=None, bpm=float(bpm), key_camelot=key, energy=None)
        for i, (bpm, key) in enumerate(zip(bpms, keys, strict=True))
    ]


def _edge_cost(tracks: list[TrackFeature]):
    by_id = {t.stable_id: t for t in tracks}

    def cost(a: str, b: str) -> float:
        score, _, _ = _score_candidate_inline(
            prev=by_id[a], cand=by_id[b], target_energy_slot=5.0, recent_artists_set=set()
        )
        return 1.0 - score

    return cost


def test_improved_j_is_within_two_percent_of_held_karp(record_property: pytest.RecordProperty) -> None:
    tracks = _tracks()
    cost = _edge_cost(tracks)
    goal = SetGoal(duration_min=48)
    beam, _ = _beam_unpinned(tracks=tracks, goal=goal)
    result = improve(beam, cost)
    _, optimum = held_karp([t.stable_id for t in tracks], cost)
    record_property("beam_only_j", round(result.j_before, 4))
    record_property("improved_j", round(result.j_after, 4))
    record_property("held_karp_j", round(optimum, 4))
    print(f"J beam-only={result.j_before:.4f} improved={result.j_after:.4f} held-karp={optimum:.4f}")
    assert result.j_before == pytest.approx(objective(beam, cost))
    assert result.j_after <= result.j_before
    assert result.j_after <= optimum * 1.02


def test_two_runs_return_the_same_order() -> None:
    tracks = _tracks()
    cost = _edge_cost(tracks)
    start = [t.stable_id for t in tracks]
    assert improve(start, cost).order == improve(start, cost).order
    # A flat cost leaves every move tied at no gain: the input order comes back as given.
    assert improve(["b", "a", "c"], lambda a, b: 0.2).order == ["b", "a", "c"]
