"""Per-bar warp map for drifted downbeats (#15273), on synthesized click grids.

No audio is committed: each fixture is a list of beat times, a steady 128 BPM
click with a stretch in the middle that drifts slower and back, smoothly or
with jitter, so `tempo_stability` marks it moving.
"""

from __future__ import annotations

import math
import random

import pytest

from apps.analysis_beatgrid.bar_warp import bar_warp_map

BPM = 128.0


def _click(beats: int = 400, *, drift_bars: tuple[int, int] = (48, 64), jitter: float = 0.0) -> list[float]:
    """A 128 BPM click whose bars in `drift_bars` slow by up to 3 percent and come back."""
    rng = random.Random(7)
    lo, hi = drift_bars
    times, t = [], 0.0
    for beat in range(beats):
        times.append(t)
        bar = beat // 4
        stretch = 1.0
        if lo <= bar < hi:
            stretch = (1.0 + 0.03 * math.sin((bar - lo) / (hi - lo) * math.pi)) * (1.0 + rng.gauss(0.0, jitter))
        t += 60.0 / BPM * stretch
    return times


@pytest.mark.parametrize(("jitter", "moving_kind"), [(0.0, None), (0.05, "unstable")])
def test_a_drifting_track_has_smaller_downbeat_error_after_the_warp(jitter: float, moving_kind: str | None) -> None:
    warp = bar_warp_map(_click(jitter=jitter))
    assert warp.verdict == "drift"
    kinds = {bar.kind for bar in warp.bars}
    assert kinds != {"steady"}
    if moving_kind is not None:
        assert moving_kind in kinds
    assert len(warp.error_before_s) == len(warp.error_after_s) == len(warp.bars) + 1
    assert sum(warp.error_after_s) < sum(warp.error_before_s)
    assert max(warp.error_after_s) < max(warp.error_before_s)
    assert max(warp.error_before_s) > 0.3  # the drift is real: a third of a second off by its end


def test_steady_bars_get_a_ratio_of_exactly_one() -> None:
    warp = bar_warp_map(_click(jitter=0.05))
    steady = [bar for bar in warp.bars if bar.kind == "steady"]
    moving = [bar for bar in warp.bars if bar.kind != "steady"]
    assert steady
    assert moving
    assert all(bar.ratio == 1.0 for bar in steady)
    assert any(bar.ratio != 1.0 for bar in moving)
    for bar in warp.bars:
        assert bar.target_end_s - bar.target_start_s == pytest.approx((bar.end_s - bar.start_s) * bar.ratio)


def test_a_steady_track_yields_an_identity_map() -> None:
    times = [i * 60.0 / BPM for i in range(400)]
    warp = bar_warp_map(times)
    assert warp.verdict == "steady"
    assert warp.is_identity
    for bar in warp.bars:
        assert (bar.target_start_s, bar.target_end_s) == (bar.start_s, bar.end_s)
    assert warp.error_after_s == warp.error_before_s
