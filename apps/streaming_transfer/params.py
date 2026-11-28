"""Shared transfer parameter validation for CLI and service layers."""

from __future__ import annotations

import math

CONFIDENCE_THRESHOLD_MESSAGE = "confidence threshold must be finite and within (0, 1]"
DURATION_TOLERANCE_MESSAGE = "duration tolerance must be a positive integer"


def is_strict_positive_int(value: object) -> bool:
    """True for int values strictly greater than zero, excluding bool."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def is_closed_unit_interval_confidence(value: object) -> bool:
    """True for finite numeric confidence in [0, 1], excluding bool."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    number = float(value)
    return math.isfinite(number) and 0.0 <= number <= 1.0


def confidence_threshold_error(value: float) -> str | None:
    if not math.isfinite(value) or not 0 < value <= 1:
        return CONFIDENCE_THRESHOLD_MESSAGE
    return None


def duration_tolerance_ms_error(value: int) -> str | None:
    if not is_strict_positive_int(value):
        return DURATION_TOLERANCE_MESSAGE
    return None


def duration_delta_ms(source_ms: int, target_ms: int) -> int:
    """Absolute source-to-target duration difference in milliseconds."""
    return abs(source_ms - target_ms)


def duration_exceeds_tolerance(source_ms: int, target_ms: int, tolerance_ms: int) -> bool:
    return duration_delta_ms(source_ms, target_ms) > tolerance_ms
