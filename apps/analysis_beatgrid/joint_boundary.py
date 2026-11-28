"""Joint tempo-and-key boundaries, scored per boundary (parent #4480).

Where a track changes tempo, key, or both, and what it is on each side. A
tempo boundary and a key boundary within 1 bar of each other are one ``both``
boundary at the tempo time. Audio-free: piecewise maps and a bar grid in.

The report keeps coverage and phase apart, per map, exactly as
``score_piecewise_maps`` returns them; nothing blends them into one number.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from typing import Literal

from apps.analysis_beatgrid.segment_score import (
    PiecewiseMap,
    SegmentMapScore,
    _values_equal_default,
    score_piecewise_maps,
)
from apps.analysis_key.giantsteps_scoring import BarGrid, bar_position_at, boundary_within_tolerance

BoundaryKind = Literal["tempo", "key", "both"]


@dataclass(frozen=True)
class JointBoundary:
    """One change point; the side values of a map that does not change there are None."""

    time_s: float
    kind: BoundaryKind
    bpm_before: float | None = None
    bpm_after: float | None = None
    key_before: object | None = None
    key_after: object | None = None


@dataclass(frozen=True)
class JointMaps:
    tempo: PiecewiseMap
    key: PiecewiseMap


@dataclass(frozen=True)
class BoundaryHit:
    truth: JointBoundary
    detected: JointBoundary | None

    @property
    def hit(self) -> bool:
        return self.detected is not None


@dataclass(frozen=True)
class JointReport:
    boundaries: tuple[BoundaryHit, ...]
    tempo: SegmentMapScore
    key: SegmentMapScore


def _changes(m: PiecewiseMap) -> list[tuple[float, object, object]]:
    return [(after.start_s, before.value, after.value) for before, after in pairwise(m.segments)]


def _bpm(value: object) -> float:
    if not isinstance(value, int | float):
        raise TypeError(f"a tempo map value must be a number, got {value!r}")
    return float(value)


def joint_boundaries(
    tempo_map: PiecewiseMap, key_map: PiecewiseMap, grid: BarGrid, *, tolerance_bars: float = 1.0
) -> tuple[JointBoundary, ...]:
    """Every tempo and key change, a key change within 1 bar of a tempo change merged into ``both``."""
    keys = _changes(key_map)
    used: set[int] = set()
    out: list[JointBoundary] = []
    for at_s, bpm_before, bpm_after in _changes(tempo_map):
        near = [
            i
            for i, (key_s, _, _) in enumerate(keys)
            if i not in used and boundary_within_tolerance(key_s, at_s, grid, tolerance_bars=tolerance_bars)
        ]
        if not near:
            out.append(JointBoundary(at_s, "tempo", bpm_before=_bpm(bpm_before), bpm_after=_bpm(bpm_after)))
            continue
        nearest = min(near, key=lambda i: abs(bar_position_at(grid, keys[i][0]) - bar_position_at(grid, at_s)))
        used.add(nearest)
        _, key_before, key_after = keys[nearest]
        out.append(
            JointBoundary(
                at_s,
                "both",
                bpm_before=_bpm(bpm_before),
                bpm_after=_bpm(bpm_after),
                key_before=key_before,
                key_after=key_after,
            )
        )
    out.extend(
        JointBoundary(key_s, "key", key_before=before, key_after=after)
        for i, (key_s, before, after) in enumerate(keys)
        if i not in used
    )
    return tuple(sorted(out, key=lambda b: b.time_s))


def _sides_match(truth: JointBoundary, detected: JointBoundary) -> bool:
    pairs = (
        (truth.bpm_before, detected.bpm_before),
        (truth.bpm_after, detected.bpm_after),
        (truth.key_before, detected.key_before),
        (truth.key_after, detected.key_after),
    )
    return truth.kind == detected.kind and all(_values_equal_default(a, b) for a, b in pairs)


def joint_report(truth: JointMaps, detected: JointMaps, grid: BarGrid, *, tolerance_bars: float = 1.0) -> JointReport:
    """Each truth boundary with the detected one that hits it (within 1 bar, same kind and side values)."""
    found = list(joint_boundaries(detected.tempo, detected.key, grid, tolerance_bars=tolerance_bars))
    hits: list[BoundaryHit] = []
    for boundary in joint_boundaries(truth.tempo, truth.key, grid, tolerance_bars=tolerance_bars):
        match = next(
            (
                d
                for d in found
                if _sides_match(boundary, d)
                and boundary_within_tolerance(d.time_s, boundary.time_s, grid, tolerance_bars=tolerance_bars)
            ),
            None,
        )
        if match is not None:
            found.remove(match)
        hits.append(BoundaryHit(boundary, match))
    return JointReport(
        boundaries=tuple(hits),
        tempo=score_piecewise_maps(truth.tempo, detected.tempo, grid, tolerance_bars=tolerance_bars),
        key=score_piecewise_maps(truth.key, detected.key, grid, tolerance_bars=tolerance_bars),
    )


__all__ = ["BoundaryHit", "JointBoundary", "JointMaps", "JointReport", "joint_boundaries", "joint_report"]
