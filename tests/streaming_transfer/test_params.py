"""Unit coverage for shared streaming_transfer parameter helpers."""

from __future__ import annotations

import math

import pytest

from apps.streaming_transfer.params import (
    confidence_threshold_error,
    duration_delta_ms,
    duration_exceeds_tolerance,
    duration_tolerance_ms_error,
    is_closed_unit_interval_confidence,
    is_strict_positive_int,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0.0, True),
        (1.0, True),
        (0.5, True),
        (1, True),
        (-0.1, False),
        (1.1, False),
        (math.nan, False),
        (math.inf, False),
        (True, False),
        ("0.5", False),
    ],
)
def test_is_closed_unit_interval_confidence(value: object, expected: bool) -> None:
    """[if] value is finite numeric in [0, 1] [then] helper accepts, [else stop]."""
    assert is_closed_unit_interval_confidence(value) is expected


def test_duration_helpers_align_with_transfer_record_tolerance() -> None:
    """[if] delta equals tolerance [then] within tolerance, [else stop]."""
    source_ms, target_ms, tolerance = 200_000, 200_500, 500
    assert duration_delta_ms(source_ms, target_ms) == 500
    assert not duration_exceeds_tolerance(source_ms, target_ms, tolerance)
    assert duration_exceeds_tolerance(source_ms, target_ms, tolerance - 1)


def test_strict_positive_int_rejects_bool() -> None:
    """[if] value is bool [then] strict positive int rejects, [else stop]."""
    assert not is_strict_positive_int(True)
    assert is_strict_positive_int(1)


def test_threshold_and_tolerance_errors_are_none_for_valid_values() -> None:
    """[if] params are in range [then] validators return None, [else stop]."""
    assert confidence_threshold_error(0.75) is None
    assert duration_tolerance_ms_error(2_000) is None
