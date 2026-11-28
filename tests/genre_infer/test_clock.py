"""UTC timestamp helper used by genre-infer persistence."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest

from apps.genre_infer.clock import utc_now_iso_seconds

_ISO_SECONDS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$")


def test_utc_now_iso_seconds_is_second_precision_utc():
    """[if] utc_now_iso_seconds runs [then] output matches second-precision UTC ISO-8601, [else stop]."""
    stamp = utc_now_iso_seconds()
    assert _ISO_SECONDS.match(stamp), f"unexpected format: {stamp!r}"
    parsed = datetime.fromisoformat(stamp)
    assert parsed.tzinfo == UTC


@pytest.mark.requirement("ENRICH-12086")
def test_utc_now_iso_seconds_tracks_wall_clock():
    """[if] utc_now_iso_seconds runs twice [then] the second stamp is not before the first, [else stop]."""
    first = utc_now_iso_seconds()
    second = utc_now_iso_seconds()
    assert datetime.fromisoformat(second) >= datetime.fromisoformat(first)
