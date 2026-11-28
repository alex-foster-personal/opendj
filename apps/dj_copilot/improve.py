"""Local improvement pass for a PLAY IT order (#10176 part 1).

The beam in ``solver.py`` builds an order left to right and never revisits an
early choice, so a set can end on a run of bad edges the beam had no room to
avoid. ``improve`` takes a finished order and repairs it with the two classic
moves for an asymmetric OPEN path (a set has a first and a last track, and
A->B is not B->A):

- Or-opt: move a run of 1 to 3 consecutive tracks elsewhere, direction kept.
- 2-opt: reverse a segment; every edge inside it flips direction, so the whole
  segment is re-costed, never assumed symmetric.

It minimises J = sum c(e) + mu * sum max(0, c(e) - tau)^2, with c(e) = 1 - the
edge score. The squared term charges a cliff far more than the same total cost
spread evenly, so even steps beat a lower sum that hides one bad transition.

Deterministic: each pass takes the single best move, ties broken by the
resulting order of stable_ids, and the time budget is checked only between
passes. Pinned positions and locked adjacencies never move.
"""

from __future__ import annotations

import itertools
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class ImproveConfig:
    tau: float = 0.5
    mu: float = 4.0
    budget_ms: float = 300.0
    or_opt_max: int = 3


CFG = ImproveConfig()

#: A move must lower J by more than this to count, so float noise ends the pass.
_MIN_GAIN = 1e-12

EdgeCost = Callable[[str, str], float]


@dataclass(frozen=True, slots=True)
class Locks:
    """What the pass may not change: pinned positions and ordered adjacent pairs."""

    positions: frozenset[int] = frozenset()
    adjacencies: frozenset[tuple[str, str]] = field(default_factory=frozenset)


@dataclass(frozen=True, slots=True)
class ImproveResult:
    order: list[str]
    j_before: float
    j_after: float


def edge_penalty(c: float, cfg: ImproveConfig = CFG) -> float:
    """One edge's share of J."""
    return c + cfg.mu * max(0.0, c - cfg.tau) ** 2


def objective(order: Sequence[str], cost: EdgeCost, cfg: ImproveConfig = CFG) -> float:
    """J for an open path: the sum of every consecutive edge's penalty."""
    return sum(edge_penalty(cost(a, b), cfg) for a, b in itertools.pairwise(order))


def _respects(order: Sequence[str], pinned: dict[int, str], adjacencies: frozenset[tuple[str, str]]) -> bool:
    if any(order[pos] != stable_id for pos, stable_id in pinned.items()):
        return False
    index = {stable_id: i for i, stable_id in enumerate(order)}
    return all(index[b] == index[a] + 1 for a, b in adjacencies)


class _Path:
    """The order as node indices plus the penalty matrix and segment prefix sums."""

    def __init__(self, nodes: list[int], weight: list[list[float]]) -> None:
        self.nodes = nodes
        self.w = weight
        n = len(nodes)
        self.fwd = [0.0] * n
        self.bwd = [0.0] * n
        for k in range(1, n):
            a, b = nodes[k - 1], nodes[k]
            self.fwd[k] = self.fwd[k - 1] + weight[a][b]
            self.bwd[k] = self.bwd[k - 1] + weight[b][a]

    def edge(self, a: int | None, b: int | None) -> float:
        return 0.0 if a is None or b is None else self.w[a][b]

    def at(self, k: int) -> int | None:
        return self.nodes[k] if 0 <= k < len(self.nodes) else None


def _or_opt_moves(path: _Path, max_len: int):
    p = path.nodes
    n = len(p)
    for length in range(1, min(max_len, n - 1) + 1):
        for i in range(n - length + 1):
            seg = p[i : i + length]
            rest = p[:i] + p[i + length :]
            prev, nxt = path.at(i - 1), path.at(i + length)
            removed = path.edge(prev, nxt) - path.edge(prev, seg[0]) - path.edge(seg[-1], nxt)
            for k in range(len(rest) + 1):
                if k == i:
                    continue
                left = rest[k - 1] if k > 0 else None
                right = rest[k] if k < len(rest) else None
                delta = removed - path.edge(left, right) + path.edge(left, seg[0]) + path.edge(seg[-1], right)
                yield delta, lambda rest=rest, k=k, seg=seg: rest[:k] + seg + rest[k:]


def _two_opt_moves(path: _Path):
    p = path.nodes
    n = len(p)
    for i in range(n - 1):
        for j in range(i + 1, n):
            prev, nxt = path.at(i - 1), path.at(j + 1)
            inside = (path.bwd[j] - path.bwd[i]) - (path.fwd[j] - path.fwd[i])
            delta = inside + path.edge(prev, p[j]) + path.edge(p[i], nxt) - path.edge(prev, p[i]) - path.edge(p[j], nxt)
            yield delta, lambda i=i, j=j: p[:i] + p[i : j + 1][::-1] + p[j + 1 :]


def _best_move(
    path: _Path, ids: list[str], pinned: dict[int, str], locks: Locks, cfg: ImproveConfig
) -> list[int] | None:
    """The single best lock-respecting move, ties to the smaller stable_id order; None at no gain."""
    best: tuple[float, tuple[str, ...]] | None = None
    best_nodes: list[int] | None = None
    for moves in (_or_opt_moves(path, cfg.or_opt_max), _two_opt_moves(path)):
        for delta, build in moves:
            if delta >= -_MIN_GAIN or (best is not None and delta > best[0]):
                continue
            nodes = build()
            candidate = tuple(ids[k] for k in nodes)
            if best is not None and (delta, candidate) >= best:
                continue
            if _respects(candidate, pinned, locks.adjacencies):
                best, best_nodes = (delta, candidate), nodes
    return best_nodes


def improve(
    order: Sequence[str],
    cost: EdgeCost,
    locks: Locks = Locks(),
    budget_ms: float = CFG.budget_ms,
    cfg: ImproveConfig = CFG,
) -> ImproveResult:
    """Or-opt and 2-opt to no gain or ``budget_ms``; return the order and J before and after."""
    ids = list(order)
    if len(set(ids)) != len(ids):
        raise ValueError("improve: order has a repeated stable_id")
    pinned = {pos: ids[pos] for pos in locks.positions}
    if not _respects(ids, pinned, locks.adjacencies):
        raise ValueError("improve: the input order already breaks a lock")
    weight = [[edge_penalty(cost(a, b), cfg) if a != b else 0.0 for b in ids] for a in ids]
    path = _Path(list(range(len(ids))), weight)
    deadline = time.perf_counter() + budget_ms / 1000.0
    while len(ids) > 2 and time.perf_counter() < deadline:
        nodes = _best_move(path, ids, pinned, locks, cfg)
        if nodes is None:
            break
        path = _Path(nodes, weight)
    improved = [ids[k] for k in path.nodes]
    return ImproveResult(order=improved, j_before=objective(ids, cost, cfg), j_after=objective(improved, cost, cfg))


__all__ = ["CFG", "ImproveConfig", "ImproveResult", "Locks", "edge_penalty", "improve", "objective"]
