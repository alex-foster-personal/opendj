"""PLAY IT slot minutes from real durations minus a 16-bar overlap (#15727).

[if] three tracks of 420 s at 128 BPM [then] starts are 0, 6.5 and 13.0 minutes, [else stop].
[if] a duration is None [then] it counts as 240 s and assumed_duration_count is 1, [else stop].
[if] every duration is 240 s and overlap_bars is 0 [then] starts equal slot * 4.0, [else stop].
"""

from __future__ import annotations

import pytest

from apps.dj_copilot.constants import AVG_TRACK_MINUTES
from apps.dj_copilot.slot_minutes import SlotMinutes, slot_start_minutes

pytestmark = pytest.mark.requirement("PLAY-16804")


def test_three_420s_tracks_at_128_bpm_overlap_30s() -> None:
    result = slot_start_minutes([420.0] * 3, [128.0] * 3)
    assert result.starts == pytest.approx((0.0, 6.5, 13.0))
    assert result.assumed_duration_count == 0


def test_none_duration_counts_as_240s_and_is_counted() -> None:
    result = slot_start_minutes([None, 420.0], [128.0, 128.0])
    assert result.starts == pytest.approx((0.0, 3.5))
    assert result.assumed_duration_count == 1


@pytest.mark.parametrize("unknown_bpm", [None, 0.0])
def test_unknown_bpm_uses_128(unknown_bpm: float | None) -> None:
    result = slot_start_minutes([420.0, 420.0], [unknown_bpm, 140.0])
    assert result.starts[1] == pytest.approx(6.5)
    assert result.assumed_duration_count == 0


def test_240s_zero_overlap_matches_avg_track_minutes() -> None:
    result = slot_start_minutes([240.0] * 6, [128.0] * 6, overlap_bars=0)
    assert result.starts == pytest.approx(tuple(slot * AVG_TRACK_MINUTES for slot in range(6)))


def test_overlap_capped_at_half_outgoing_track() -> None:
    assert slot_start_minutes([40.0, 300.0], [128.0, 128.0]).starts[1] == pytest.approx(20 / 60)
    assert slot_start_minutes([200.0, 300.0], [30.0, 128.0]).starts[1] == pytest.approx(100 / 60)


def test_overlap_uses_outgoing_bpm() -> None:
    result = slot_start_minutes([420.0] * 3, [64.0, 128.0, 128.0])
    assert result.starts[1] == pytest.approx(6.0)
    assert result.starts[2] == pytest.approx(12.5)


def test_length_mismatch_raises() -> None:
    with pytest.raises(ValueError):
        slot_start_minutes([420.0], [128.0, 128.0])


def test_negative_overlap_raises() -> None:
    with pytest.raises(ValueError):
        slot_start_minutes([420.0], [128.0], overlap_bars=-1)


def test_empty_input() -> None:
    assert slot_start_minutes([], []) == SlotMinutes(starts=(), assumed_duration_count=0)
