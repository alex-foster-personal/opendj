"""Locked opener and closer, locked adjacent pairs and no-go pairs for a set order (issue #15956).

The pure constraint core of #10178: ``validate_order_locks`` refuses constraints that
name unknown tracks or contradict each other, naming both clashing constraints, and
``order_lock_violations`` lists every rule a proposed order breaks. A lock ``(a, b)``
means ``b`` plays directly after ``a``; a no-go ``(a, b)`` means ``b`` never plays
directly after ``a`` (``b`` then ``a`` is allowed). The solver and route wiring is the
rest of #10178.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass

from .pinning import PinUnsatisfiableError

Pair = tuple[str, str]


@dataclass(frozen=True, slots=True)
class OrderLocks:
    opener: str | None = None
    closer: str | None = None
    locks: tuple[Pair, ...] = ()
    no_go: tuple[Pair, ...] = ()


def _pair(kind: str, pair: Pair) -> str:
    return f"{kind}({pair[0]},{pair[1]})"


def _clash(first: str, second: str) -> PinUnsatisfiableError:
    error = PinUnsatisfiableError("pin_unsatisfiable")
    error.args = (f"pin_unsatisfiable: {first} vs {second}",)
    return error


def _end_clash(lock: Pair, locks: OrderLocks) -> str | None:
    if locks.closer is not None and lock[0] == locks.closer:
        return f"closer({locks.closer})"
    if locks.opener is not None and lock[1] == locks.opener:
        return f"opener({locks.opener})"
    return None


def _first_clash(locks: OrderLocks) -> tuple[str, str] | None:
    no_go = set(locks.no_go)
    by_successor: dict[str, Pair] = {}
    by_predecessor: dict[str, Pair] = {}
    for lock in dict.fromkeys(locks.locks):
        end = _end_clash(lock, locks)
        if end is not None:
            return _pair("lock", lock), end
        if lock in no_go:
            return _pair("lock", lock), _pair("no_go", lock)
        for seen, key in ((by_successor, lock[1]), (by_predecessor, lock[0])):
            other = seen.setdefault(key, lock)
            if other != lock:
                return _pair("lock", other), _pair("lock", lock)
    return None


def validate_order_locks(locks: OrderLocks, known_ids: Collection[str]) -> None:
    """Raise ``PinUnsatisfiableError`` for unknown ids (``unknown_ids``) or contradicting constraints."""
    named = {track for pair in (*locks.locks, *locks.no_go) for track in pair}
    missing = tuple(sorted(named.difference(known_ids)))
    if missing:
        raise PinUnsatisfiableError("unknown_ids", missing=missing)
    clash = _first_clash(locks)
    if clash is not None:
        raise _clash(*clash)


def _end_violations(order: Sequence[str], locks: OrderLocks) -> list[str]:
    first = order[0] if order else "nothing"
    last = order[-1] if order else "nothing"
    broken = []
    if locks.opener is not None and first != locks.opener:
        broken.append(f"opener({locks.opener}): the order starts with {first}")
    if locks.closer is not None and last != locks.closer:
        broken.append(f"closer({locks.closer}): the order ends with {last}")
    return broken


def order_lock_violations(order: Sequence[str], locks: OrderLocks) -> list[str]:
    """One entry per rule ``order`` breaks; ``[]`` when it honours every lock, no-go, opener and closer."""
    follows = set(zip(order, order[1:], strict=False))
    broken = [
        f"{_pair('lock', lock)}: {lock[1]} is not directly after {lock[0]}"
        for lock in locks.locks
        if lock not in follows
    ]
    broken += [
        f"{_pair('no_go', pair)}: {pair[1]} is directly after {pair[0]}" for pair in locks.no_go if pair in follows
    ]
    return broken + _end_violations(order, locks)


__all__ = ["OrderLocks", "order_lock_violations", "validate_order_locks"]
