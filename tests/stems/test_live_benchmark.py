"""Supplied XRUN policy inputs, not measurements of live audio performance."""

from __future__ import annotations

from typing import cast

import pytest

from apps.stems.live_benchmark import S1_XRUN_DELTA_MAX, evaluate_live_generation_xruns
from apps.stems.live_capability import LiveStemsCapabilityError


@pytest.mark.requirement("RB-PERFORMANCE-16601")
def test_xrun_delta_max_is_locked_to_zero() -> None:
    """[if] the XRUN delta policy is read [then] its maximum is exactly zero, [else stop]."""
    assert S1_XRUN_DELTA_MAX == 0


@pytest.mark.requirement("RB-PERFORMANCE-16601")
@pytest.mark.parametrize(
    ("live_off_xruns", "live_on_xruns", "expected"),
    [
        (0, 0, True),
        (5, 5, True),
        (5, 4, True),
        (0, 1, False),
        (5, 6, False),
        (5, 12, False),
        (2**100, 2**100 + 1, False),
    ],
)
def test_xrun_delta_decision(live_off_xruns: int, live_on_xruns: int, expected: bool) -> None:
    """[if] valid XRUN counts are compared [then] any added XRUN refuses, [else stop]."""
    assert evaluate_live_generation_xruns(live_off_xruns=live_off_xruns, live_on_xruns=live_on_xruns) is expected


@pytest.mark.requirement("RB-PERFORMANCE-16601")
@pytest.mark.parametrize("field", ["live_off_xruns", "live_on_xruns"])
@pytest.mark.parametrize("invalid", [-1, None, True, False, 0.5, 1.0, float("nan"), float("inf"), float("-inf"), "0"])
def test_invalid_xrun_counts_raise(field: str, invalid: object) -> None:
    """[if] either XRUN count is invalid [then] its field is named in an error, [else stop]."""
    counts: dict[str, int | None] = {"live_off_xruns": 0, "live_on_xruns": 0}
    counts[field] = cast(int | None, invalid)
    with pytest.raises(LiveStemsCapabilityError, match=rf"{field}.*nonnegative integer XRUN count"):
        evaluate_live_generation_xruns(**counts)


@pytest.mark.requirement("RB-PERFORMANCE-16601")
@pytest.mark.parametrize("count", [-1, None])
def test_both_xrun_counts_invalid(count: int | None) -> None:
    """[if] both XRUN counts are negative or missing [then] evaluation raises, [else stop]."""
    with pytest.raises(LiveStemsCapabilityError, match=r"live_off_xruns.*nonnegative integer XRUN count"):
        evaluate_live_generation_xruns(live_off_xruns=count, live_on_xruns=count)


@pytest.mark.requirement("RB-PERFORMANCE-16601")
@pytest.mark.parametrize("counts", [{}, {"live_off_xruns": 0}, {"live_on_xruns": 0}])
def test_omitted_xrun_counts_raise(counts: dict[str, int]) -> None:
    """[if] either XRUN argument is omitted [then] TypeError prevents a default pass, [else stop]."""
    with pytest.raises(TypeError, match=r"live_(off|on)_xruns"):
        evaluate_live_generation_xruns(**counts)
