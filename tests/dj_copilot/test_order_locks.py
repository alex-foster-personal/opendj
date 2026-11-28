"""Locked opener and closer, locked pairs and no-go pairs for a set order (issue #15956).

- if a lock or no-go names an unknown stable id then validate_order_locks raises unknown_ids with exactly those ids, sorted
- if two constraints contradict then it raises pin_unsatisfiable naming both, and consistent constraints raise nothing
- if order_lock_violations gets an order then it returns one entry per broken rule, [] for an honouring order, and a no-go is directional
"""

from __future__ import annotations

import pytest

from apps.dj_copilot.order_locks import OrderLocks, order_lock_violations, validate_order_locks
from apps.dj_copilot.pinning import PinUnsatisfiableError

KNOWN = ("a", "b", "c", "d", "e")


def test_unknown_ids_in_locks_or_no_go_are_named_sorted() -> None:
    """[if] a lock or no-go names a stable id not in known_ids [then] unknown_ids with exactly those ids sorted, [else stop]."""
    locks = OrderLocks(locks=(("a", "zed"),), no_go=(("yak", "b"), ("c", "d")))
    with pytest.raises(PinUnsatisfiableError) as refused:
        validate_order_locks(locks, KNOWN)
    assert refused.value.reason == "unknown_ids"
    assert refused.value.missing == ("yak", "zed")


@pytest.mark.parametrize(
    ("locks", "first", "second"),
    [
        (OrderLocks(closer="a", locks=(("a", "b"),)), "lock(a,b)", "closer(a)"),
        (OrderLocks(opener="b", locks=(("a", "b"),)), "lock(a,b)", "opener(b)"),
        (OrderLocks(locks=(("a", "b"),), no_go=(("a", "b"),)), "lock(a,b)", "no_go(a,b)"),
        (OrderLocks(locks=(("a", "c"), ("b", "c"))), "lock(a,c)", "lock(b,c)"),
        (OrderLocks(locks=(("a", "b"), ("a", "c"))), "lock(a,b)", "lock(a,c)"),
    ],
)
def test_contradicting_constraints_name_both_clashing_constraints(locks: OrderLocks, first: str, second: str) -> None:
    """[if] two constraints contradict [then] pin_unsatisfiable names both clashing constraints, [else stop]."""
    with pytest.raises(PinUnsatisfiableError) as refused:
        validate_order_locks(locks, KNOWN)
    assert refused.value.reason == "pin_unsatisfiable"
    assert f"{first} vs {second}" in str(refused.value)


def test_consistent_constraints_raise_nothing() -> None:
    """[if] the constraints are consistent [then] validate_order_locks raises nothing, [else stop]."""
    locks = OrderLocks(
        opener="a", closer="e", locks=(("a", "b"), ("b", "c"), ("b", "c")), no_go=(("c", "b"), ("d", "a"))
    )
    validate_order_locks(locks, KNOWN)


def test_order_lock_violations_lists_each_broken_rule_and_no_go_is_directional() -> None:
    """[if] order_lock_violations gets an order [then] one entry per broken rule, [] when honoured, and a no-go is directional, [else stop]."""
    locks = OrderLocks(opener="a", closer="e", locks=(("a", "b"),), no_go=(("c", "d"),))
    assert order_lock_violations(["a", "b", "d", "c", "e"], locks) == []

    broken = order_lock_violations(["b", "c", "d", "a"], locks)
    assert len(broken) == 4
    assert [entry.split(":")[0] for entry in broken] == ["lock(a,b)", "no_go(c,d)", "opener(a)", "closer(e)"]
