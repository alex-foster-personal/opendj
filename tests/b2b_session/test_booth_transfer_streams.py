"""Stream count and range-planning tests for booth transfer.

[if] booth stream or range planning regresses [then] these assertions fail, [else stop].
"""

from __future__ import annotations

import itertools

import pytest

from apps.b2b_session import booth_transfer as bt
from apps.b2b_session import peer_usb_cache as cache

pytestmark = [pytest.mark.requirement(f"B2BBOOTH-{n}") for n in range(40, 49)]


def test_streams_for_picks_16_up_to_32_mb_and_32_above() -> None:
    assert bt.streams_for(1) == 16
    assert bt.streams_for(32 * 1024**2) == 16
    assert bt.streams_for(32 * 1024**2 + 1) == 32
    assert bt.streams_for(60 * 1024**2) == 32
    with pytest.raises(ValueError, match="positive"):
        bt.streams_for(0)


@pytest.mark.parametrize(("size", "streams"), [(1, 16), (15, 16), (16, 16), (1000, 16), (10_000_019, 32)])
def test_plan_ranges_covers_the_file_exactly_once(size: int, streams: int) -> None:
    ranges = cache.plan_ranges(size, streams)
    assert len(ranges) == min(size, streams)
    assert ranges[0][0] == 0 and ranges[-1][1] == size - 1
    for (_, end), (start, _) in itertools.pairwise(ranges):
        assert start == end + 1
    assert sum(e - s + 1 for s, e in ranges) == size
