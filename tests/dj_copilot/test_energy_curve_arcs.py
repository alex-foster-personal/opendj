"""Named energy arcs for a PLAY IT goal (spec 06 section 3 "Arc", issue #10409).

[if] the default arc drifts from today's curve, or an arc misses its shape [then] PLAY IT orders a set to the wrong energy, [else stop].
"""

from __future__ import annotations

from itertools import pairwise

import pytest

from apps.dj_copilot.constants import AVG_TRACK_MINUTES
from apps.dj_copilot.energy_curve import target_energy_at
from apps.dj_copilot.set_goal import WAVE_AMPLITUDE, WAVE_PERIOD_TRACKS, SetGoal, set_goal_from_dict, set_goal_to_dict

pytestmark = pytest.mark.requirement("PLAY-15940")


def _goal(**kwargs: object) -> SetGoal:
    fields: dict[str, object] = {"duration_min": 60, "floor_energy": 3, "ceiling_energy": 9, **kwargs}
    return SetGoal(**fields)  # type: ignore[arg-type]


@pytest.mark.parametrize("peak_at_min", [None, 40, 0, 60])
def test_the_default_arc_is_todays_peak_at_curve(peak_at_min: int | None) -> None:
    """[if] arc is peak_at or omitted [then] target_energy_at returns what the original curve returns for the goal, [else stop]."""
    omitted = _goal(peak_at_min=peak_at_min, close_on_energy=5)
    explicit = _goal(peak_at_min=peak_at_min, close_on_energy=5, arc="peak_at")
    for minute in range(0, 61, 5):
        assert target_energy_at(omitted, minute) == target_energy_at(explicit, minute)
    if peak_at_min == 40:
        assert target_energy_at(omitted, 0) == 3.0
        assert target_energy_at(omitted, 40) == 9.0
        assert target_energy_at(omitted, 60) == 5.0
    assert set_goal_from_dict(set_goal_to_dict(explicit)) == explicit


def test_build_climbs_floor_to_ceiling_and_wind_down_reverses_it() -> None:
    """[if] arc is build over 60 minutes, floor 3, ceiling 9 [then] the target is 3, 6, 9 at 0, 30, 60, and wind_down the reverse, [else stop]."""
    build = _goal(arc="build")
    assert [target_energy_at(build, m) for m in (0, 30, 60)] == [3.0, 6.0, 9.0]
    wind = _goal(arc="wind_down")
    assert [target_energy_at(wind, m) for m in (0, 30, 60)] == [9.0, 6.0, 3.0]


def test_plateau_holds_the_ceiling_and_wave_swings_with_a_five_track_period() -> None:
    """[if] arc is plateau or wave [then] plateau holds the ceiling from 15 to 85 percent and wave peaks every 5 tracks within +/- 2, [else stop]."""
    plateau = _goal(arc="plateau")
    assert target_energy_at(plateau, 0) == 3.0
    assert target_energy_at(plateau, 0.15 * 60) == pytest.approx(9.0)
    assert all(target_energy_at(plateau, m) == 9.0 for m in (9.5, 20, 30, 45, 51))
    assert target_energy_at(plateau, 60) == pytest.approx(3.0)

    wave = _goal(arc="wave", duration_min=120)
    midline = (3 + 9) / 2
    values = [target_energy_at(wave, k * AVG_TRACK_MINUTES) for k in range(30)]
    assert all(abs(v - midline) <= WAVE_AMPLITUDE + 1e-9 for v in values)
    peaks = [k for k in range(1, 29) if values[k] > values[k - 1] and values[k] >= values[k + 1]]
    assert len(peaks) >= 3
    assert {b - a for a, b in pairwise(peaks)} == {WAVE_PERIOD_TRACKS}


def test_free_has_no_target_and_an_unknown_arc_is_refused() -> None:
    """[if] arc is free or not a named arc [then] free has no target and an unknown arc raises naming the arcs, [else stop]."""
    assert target_energy_at(_goal(arc="free"), 30) is None
    with pytest.raises(ValueError, match="peak_at, build, plateau, wave, wind_down, free"):
        _goal(arc="spiral")
