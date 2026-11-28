"""Target energy curve for PLAY IT, one shape per named arc (spec 06 section 3, issue #10409)."""

from __future__ import annotations

import math

from .constants import AVG_TRACK_MINUTES
from .set_goal import WAVE_AMPLITUDE, WAVE_PERIOD_TRACKS, SetGoal

#: The plateau arc ramps over the first and last 15 % of the set and holds the ceiling between.
PLATEAU_RAMP_FRACTION = 0.15


def _lerp(start: float, end: float, frac: float) -> float:
    return start + (end - start) * frac


def _arc_energy(goal: SetGoal, clamped: float) -> float | None:
    floor = float(goal.floor_energy)
    ceiling = float(goal.ceiling_energy)
    end_t = float(goal.duration_min)
    frac = clamped / end_t
    if goal.arc == "build":
        return _lerp(floor, ceiling, frac)
    if goal.arc == "wind_down":
        return _lerp(ceiling, floor, frac)
    if goal.arc == "plateau":
        close = floor if goal.close_on_energy is None else float(goal.close_on_energy)
        if frac < PLATEAU_RAMP_FRACTION:
            return _lerp(floor, ceiling, frac / PLATEAU_RAMP_FRACTION)
        if frac <= 1 - PLATEAU_RAMP_FRACTION:
            return ceiling
        return _lerp(ceiling, close, (frac - (1 - PLATEAU_RAMP_FRACTION)) / PLATEAU_RAMP_FRACTION)
    if goal.arc == "wave":
        tracks = clamped / AVG_TRACK_MINUTES
        return (floor + ceiling) / 2.0 + WAVE_AMPLITUDE * math.sin(2 * math.pi * tracks / WAVE_PERIOD_TRACKS)
    # free: no target; only the solver's jump penalty shapes the set.
    return None


def target_energy_at(goal: SetGoal, position_min: float) -> float | None:
    """Target energy at ``position_min`` minutes for the goal's arc; None for the ``free`` arc."""
    clamped = max(0.0, min(float(position_min), float(goal.duration_min)))

    if goal.arc != "peak_at":
        return _arc_energy(goal, clamped)

    if goal.peak_at_min is None:
        return (float(goal.floor_energy) + float(goal.ceiling_energy)) / 2.0

    close = float(goal.floor_energy) if goal.close_on_energy is None else float(goal.close_on_energy)
    peak = float(goal.ceiling_energy)
    floor = float(goal.floor_energy)
    peak_t = float(goal.peak_at_min)
    end_t = float(goal.duration_min)

    if clamped <= peak_t:
        if peak_t == 0.0:
            return peak
        frac = clamped / peak_t
        return floor + (peak - floor) * frac

    if end_t == peak_t:
        return close
    frac = (clamped - peak_t) / (end_t - peak_t)
    return peak + (close - peak) * frac
