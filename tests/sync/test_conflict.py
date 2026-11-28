"""[if] equal-stamp conflict inputs compete [then] rule-table order keeps outcomes, [else stop]."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

import pytest

from apps.sync import conflict as conflict_mod
from apps.sync.conflict import ConflictInput, resolve_conflict_input

pytestmark = [pytest.mark.requirement("SYNC-05"), pytest.mark.requirement("SYNC-06")]

_EXPECTED_RULE_ORDER: tuple[str, ...] = (
    "_rule_equal_values",
    "_rule_rating_zero_is_unrated",
    "_rule_bpm_empty_side",
    "_rule_generic_empty_side",
    "_rule_prefer_rb",
    "_rule_prefer_djay",
    "_rule_newest_within_window",
    "_rule_rb_canonical_fallback",
)


def test_conflict_input_rules_match_extracted_table_order() -> None:
    """Walk order matches private-path-redacted."""
    names = tuple(rule.__name__ for rule in conflict_mod._CONFLICT_INPUT_RULES)
    assert names == _EXPECTED_RULE_ORDER


@pytest.mark.parametrize(
    ("field", "rb_value", "djay_value", "prefer", "expected"),
    [
        ("rating", 5, 3, "newest", "conflict"),
        ("bpm", 128.0, 130.0, "newest", "conflict"),
        ("rating", 5, 3, "rb", "accept_rb"),
        ("rating", 5, 3, "djay", "accept_djay"),
        ("tags", "house", "techno", "newest", "conflict"),
    ],
    ids=[
        "rating_newest_tie",
        "bpm_newest_tie",
        "rating_prefer_rb_tie",
        "rating_prefer_djay_tie",
        "generic_field_newest_tie",
    ],
)
def test_equal_stamp_competing_values_preserve_established_resolution(
    field: str,
    rb_value: object,
    djay_value: object,
    prefer: Literal["rb", "djay", "newest"],
    expected: str,
) -> None:
    """Equal modification stamps with populated competing values stay deterministic."""
    stamp = datetime(2026, 4, 17, 12, 0, tzinfo=UTC)
    inp = ConflictInput(
        field=field,
        rb_value=rb_value,
        djay_value=djay_value,
        rb_modified_at=stamp,
        djay_modified_at=stamp,
        prefer=prefer,
    )
    assert resolve_conflict_input(inp) == expected
