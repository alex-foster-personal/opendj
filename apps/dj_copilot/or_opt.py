"""Or-opt one-track relocation pass for a PLAY IT order (spec 06 section 3, trap 1).

The forward beam never revisits a choice, so a poor fit can be stranded at the end. This pass
repeatedly applies the single-track relocation that most lowers the summed edge cost of adjacent
pairs. Pure and deterministic: a pinned position is never moved into or out of, cost ties go to
the lexicographically smaller resulting stable_id sequence, and the injected clock bounds the run.
Not wired into `suggest_order` yet.

Requirements (mini-PRD):
  / A relocation is kept only when it strictly lowers the total edge cost.
    [if] an order that is already locally optimal comes back changed [then] broken
  / Fixed positions keep their tracks: no move may shift any position it spans.
    [if] the only improving move touches fixed position 0 and it is applied [then] broken
  / The budget is checked after every improvement.
    [if] the clock passes budget_ms after the first improvement and the pass keeps going [then] broken
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Sequence
from itertools import pairwise


def _total_cost(order: Sequence[str], edge_cost: Callable[[str, str], float]) -> float:
    return sum(edge_cost(a, b) for a, b in pairwise(order))


def _relocated(order: Sequence[str], source: int, target: int) -> list[str]:
    moved = list(order)
    track = moved.pop(source)
    moved.insert(target, track)
    return moved


def or_opt_relocate(
    order: Sequence[str],
    edge_cost: Callable[[str, str], float],
    fixed_positions: Collection[int],
    budget_ms: float,
    clock: Callable[[], float] = time.perf_counter,
) -> list[str]:
    """The order after best-improvement single-track relocations, within `budget_ms` of `clock`."""
    started = clock()
    fixed = frozenset(fixed_positions)
    current = list(order)
    cost = _total_cost(current, edge_cost)
    size = len(current)
    while True:
        best: tuple[float, list[str]] | None = None
        for source in range(size):
            for target in range(size):
                if source == target or any(p in fixed for p in range(min(source, target), max(source, target) + 1)):
                    continue
                candidate = _relocated(current, source, target)
                candidate_cost = _total_cost(candidate, edge_cost)
                if candidate_cost >= cost:
                    continue
                if best is None or (candidate_cost, candidate) < best:
                    best = (candidate_cost, candidate)
        if best is None:
            return current
        cost, current = best
        if (clock() - started) * 1000 >= budget_ms:
            return current
