"""Held-Karp exact solver for small PLAY IT instances (#10176 part 1).

The yardstick ``improve`` is measured against: the minimum-J open path over
every order of at most 12 tracks, by dynamic programming over subsets
(O(2^n * n^2)). Imported only by tests; nothing at runtime should pay for it.
"""

from __future__ import annotations

from collections.abc import Sequence

from .improve import CFG, EdgeCost, ImproveConfig, edge_penalty

MAX_TRACKS = 12


def held_karp(ids: Sequence[str], cost: EdgeCost, cfg: ImproveConfig = CFG) -> tuple[list[str], float]:
    """The minimum-J order of ``ids`` and its J. Ties go to the smaller order of stable_ids."""
    nodes = sorted(ids)
    n = len(nodes)
    if n > MAX_TRACKS:
        raise ValueError(f"held_karp: {n} tracks is over the {MAX_TRACKS} the oracle is for")
    if n < 2:
        return list(nodes), 0.0
    w = _penalties(nodes, cost, cfg)
    full = (1 << n) - 1
    # best[mask][last] = (J, path) of the cheapest path visiting `mask`, ending at `last`.
    best: list[list[tuple[float, tuple[int, ...]] | None]] = [[None] * n for _ in range(1 << n)]
    for k in range(n):
        best[1 << k][k] = (0.0, (k,))
    for mask in range(1, full + 1):
        for last in range(n):
            here = best[mask][last]
            if here is not None:
                _extend(best, mask, last, here, w)
    j, path = min(entry for entry in best[full] if entry is not None)
    return [nodes[k] for k in path], j


def _penalties(nodes: list[str], cost: EdgeCost, cfg: ImproveConfig) -> list[list[float]]:
    return [[edge_penalty(cost(a, b), cfg) for b in nodes] for a in nodes]


def _extend(
    best: list[list[tuple[float, tuple[int, ...]] | None]],
    mask: int,
    last: int,
    here: tuple[float, tuple[int, ...]],
    w: list[list[float]],
) -> None:
    """Relax every one-track extension of the path ``here`` (ends at ``last``, visits ``mask``)."""
    for nxt in range(len(w)):
        if mask & (1 << nxt):
            continue
        step = (here[0] + w[last][nxt], (*here[1], nxt))
        slot = best[mask | (1 << nxt)][nxt]
        if slot is None or step < slot:
            best[mask | (1 << nxt)][nxt] = step


__all__ = ["MAX_TRACKS", "held_karp"]
