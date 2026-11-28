"""PLAY IT slot minutes from real durations minus a 16-bar overlap (spec 06 trap 7, #15727).

Places each slot on the set's minute axis by the running total of real track durations,
less a mix overlap per edge: 16 bars of 4 beats at the outgoing track's BPM, never more
than half that track. Missing durations are assumed (and counted); missing tempos use 128.

[if] three tracks of 420 s at 128 BPM [then] starts are 0, 6.5 and 13.0 minutes, [else stop].
[if] a duration is None [then] it counts as 240 s and assumed_duration_count is 1, [else stop].
[if] every duration is 240 s and overlap_bars is 0 [then] starts equal slot * 4.0, [else stop].
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from apps.dj_copilot.constants import AVG_TRACK_MINUTES

BEATS_PER_BAR: int = 4
DEFAULT_OVERLAP_BARS: int = 16
FALLBACK_DURATION_S: float = AVG_TRACK_MINUTES * 60.0
FALLBACK_BPM: float = 128.0


@dataclass(frozen=True)
class SlotMinutes:
    starts: tuple[float, ...]
    assumed_duration_count: int


# -----------------------------------------------------------------------------
# helpers


def _is_known(value: float | None) -> bool:
    return value is not None and value > 0


def _known_or(value: float | None, fallback: float) -> float:
    return value if value is not None and value > 0 else fallback


def _edge_overlap_s(duration_s: float, bpm: float, overlap_bars: int) -> float:
    return min(overlap_bars * BEATS_PER_BAR * 60.0 / bpm, duration_s / 2.0)


# -----------------------------------------------------------------------------
# public


def slot_start_minutes(
    durations_s: Sequence[float | None],
    bpms: Sequence[float | None],
    *,
    overlap_bars: int = DEFAULT_OVERLAP_BARS,
    fallback_duration_s: float = FALLBACK_DURATION_S,
    fallback_bpm: float = FALLBACK_BPM,
) -> SlotMinutes:
    if len(durations_s) != len(bpms):
        raise ValueError(f"durations_s has {len(durations_s)} items but bpms has {len(bpms)}")
    if overlap_bars < 0:
        raise ValueError(f"overlap_bars must be >= 0, got {overlap_bars}")
    if fallback_duration_s <= 0 or fallback_bpm <= 0:
        raise ValueError("fallback_duration_s and fallback_bpm must be > 0")

    durations = [_known_or(d, fallback_duration_s) for d in durations_s]
    tempos = [_known_or(b, fallback_bpm) for b in bpms]
    assumed = sum(1 for d in durations_s if not _is_known(d))

    starts: list[float] = []
    position_s = 0.0
    for duration_s, bpm in zip(durations, tempos, strict=True):
        starts.append(position_s / 60.0)
        position_s += duration_s - _edge_overlap_s(duration_s, bpm, overlap_bars)
    return SlotMinutes(starts=tuple(starts), assumed_duration_count=assumed)
