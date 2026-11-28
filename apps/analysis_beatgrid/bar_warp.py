"""Per-bar warp map: move drifted downbeats onto a steady grid (#11187 part 1).

A track whose tempo wanders (verdict `drift`, or bars `tempo_stability` marks
`unstable`, `ramp` or `jump`) has downbeats that miss a steady bar grid by an
amount that grows through the moving stretch. This module plans the time
stretch that would put them back, one ratio per bar; rendering audio with it
is part 2.

The steady grid is anchored on the first downbeat and paced by the median beat
of the bars `tempo_stability` calls steady, so a steady bar is already where the
grid wants it. Rules:

- a `steady` bar keeps ratio exactly 1.0, whatever its small error;
- a moving bar is stretched so its closing downbeat lands on the grid (ratio =
  target length / source length, > 1 slows it down);
- a moving bar whose grid downbeat is not after its warped start (it would need
  negative time) keeps ratio 1.0 rather than invent one;
- a track with verdict `steady` gets the identity map.

The map returns the downbeat timing error against the grid both before and
after the warp, per downbeat, so a caller can show what it would fix.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass

from apps.analysis_beatgrid.tempo_stability import Kind, TempoSegment, Verdict, _Bar, _bars, tempo_stability


@dataclass(frozen=True)
class BarWarp:
    start_s: float
    end_s: float
    kind: Kind
    #: Target length over source length; exactly 1.0 for an untouched bar.
    ratio: float
    target_start_s: float
    target_end_s: float


@dataclass(frozen=True)
class BarWarpMap:
    verdict: Verdict
    nominal_bpm: float
    bars: tuple[BarWarp, ...]
    #: |downbeat - steady grid| per downbeat (every bar start plus the last bar end), seconds.
    error_before_s: tuple[float, ...]
    error_after_s: tuple[float, ...]

    @property
    def is_identity(self) -> bool:
        return all(bar.ratio == 1.0 for bar in self.bars)


def _kind_at(segments: Sequence[TempoSegment], start_s: float) -> Kind:
    for segment in segments:
        if segment.start_s <= start_s < segment.end_s:
            return segment.kind
    return "steady"


def _downbeat_grid(bars: Sequence[_Bar], kinds: Sequence[Kind], nominal_bpm: float) -> list[float]:
    """Grid time of every downbeat, counted in beats (the last bar can carry the tail beat).

    Paced by the steady bars themselves, so they sit on the grid and only the moving stretch is
    off it; the nominal tempo (rounded, and from the detector's longest segment) is the fallback.
    """
    steady = [
        (bar.end_s - bar.start_s) / bar.intervals for bar, kind in zip(bars, kinds, strict=True) if kind == "steady"
    ]
    beat_s = statistics.median(steady) if steady else 60.0 / nominal_bpm
    grid = [bars[0].start_s]
    for bar in bars:
        grid.append(grid[-1] + bar.intervals * beat_s)
    return grid


def _warps(bars: Sequence[_Bar], kinds: Sequence[Kind], grid: Sequence[float]) -> list[BarWarp]:
    warps: list[BarWarp] = []
    cursor = grid[0]
    for index, (bar, kind) in enumerate(zip(bars, kinds, strict=True)):
        source = bar.end_s - bar.start_s
        target = grid[index + 1] - cursor
        ratio = target / source if kind != "steady" and target > 0 else 1.0
        length = source * ratio
        warps.append(BarWarp(bar.start_s, bar.end_s, kind, ratio, cursor, cursor + length))
        cursor += length
    return warps


def _errors(downbeats: Sequence[float], grid: Sequence[float]) -> tuple[float, ...]:
    return tuple(abs(t - g) for t, g in zip(downbeats, grid, strict=True))


def bar_warp_map(beat_times_s: Sequence[float]) -> BarWarpMap:
    """The per-bar stretch that puts each drifted downbeat on a steady grid."""
    stability = tempo_stability(beat_times_s)
    bars = _bars([float(t) for t in beat_times_s])
    segments = () if stability.verdict == "steady" else stability.segments
    kinds = [_kind_at(segments, bar.start_s) for bar in bars]
    grid = _downbeat_grid(bars, kinds, stability.nominal_bpm)
    warps = _warps(bars, kinds, grid)
    return BarWarpMap(
        verdict=stability.verdict,
        nominal_bpm=stability.nominal_bpm,
        bars=tuple(warps),
        error_before_s=_errors([bar.start_s for bar in bars] + [bars[-1].end_s], grid),
        error_after_s=_errors([warp.target_start_s for warp in warps] + [warps[-1].target_end_s], grid),
    )


__all__ = ["BarWarp", "BarWarpMap", "bar_warp_map"]
