"""Or-opt one-track relocation over a fixture edge-cost table.

[if] Or-opt misses the improving move, moves an optimal or pinned order, or overruns its budget [then] PLAY IT strands tracks, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import pairwise

import pytest

from apps.dj_copilot.or_opt import or_opt_relocate

pytestmark = pytest.mark.requirement("PLAY-15883")

CHEAP = 1.0
DEAR = 10.0


def _chain_cost(*chain: str):
    """Directed cost: 1 for each consecutive pair of `chain`, 10 for every other pair."""
    cheap = set(pairwise(chain))
    return lambda a, b: CHEAP if (a, b) in cheap else DEAR


def test_the_one_improving_relocation_is_found_and_the_pass_is_deterministic() -> None:
    """[if] one track's relocation lowers the total cost [then] or_opt_relocate returns exactly that order, twice alike, [else stop]."""
    cost = _chain_cost("a", "b", "f", "c", "d", "e")
    order = ["a", "b", "c", "d", "e", "f"]
    first = or_opt_relocate(order, cost, fixed_positions=(), budget_ms=60_000)
    assert first == ["a", "b", "f", "c", "d", "e"]
    assert or_opt_relocate(order, cost, fixed_positions=(), budget_ms=60_000) == first
    assert order == ["a", "b", "c", "d", "e", "f"], "the input order is not mutated"


def test_a_locally_optimal_or_pinned_order_comes_back_unchanged() -> None:
    """[if] the order is locally optimal, or every better move touches fixed position 0 [then] the input order comes back, [else stop]."""
    cost = _chain_cost("a", "b", "f", "c", "d", "e")
    optimal = ["a", "b", "f", "c", "d", "e"]
    assert or_opt_relocate(optimal, cost, fixed_positions=(), budget_ms=60_000) == optimal

    pinned_cost = _chain_cost("a", "b", "c", "d", "e", "f")
    pinned = ["f", "a", "b", "c", "d", "e"]
    assert or_opt_relocate(pinned, pinned_cost, fixed_positions={0}, budget_ms=60_000) == pinned
    assert or_opt_relocate(pinned, pinned_cost, fixed_positions=(), budget_ms=60_000) == ["a", "b", "c", "d", "e", "f"]


def test_a_clock_past_the_budget_after_the_first_improvement_returns_it() -> None:
    """[if] the clock passes budget_ms after the first improvement [then] that first improved order comes back, [else stop]."""
    cost = _chain_cost("a", "b", "c", "d", "e", "f")
    order = ["b", "a", "c", "d", "f", "e"]
    assert or_opt_relocate(order, cost, fixed_positions=(), budget_ms=60_000) == ["a", "b", "c", "d", "e", "f"]

    readings: Iterator[float] = iter([0.0, 5.0])
    calls: list[float] = []

    def clock() -> float:
        calls.append(next(readings))
        return calls[-1]

    # Two improving moves tie at cost 23 from `order`; the smaller stable_id sequence wins.
    assert or_opt_relocate(order, cost, fixed_positions=(), budget_ms=100, clock=clock) == [
        "a",
        "b",
        "c",
        "d",
        "f",
        "e",
    ]
    assert len(calls) == 2
