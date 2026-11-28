"""scripts/ci_slow_walk.py bounds slow-walk probe age for test-infra.

[if] slow-walk decisions treat stale or timestampless probes as current [then] fail here, [else stop].
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from scripts.ci_slow_walk import (
    DEFAULT_AGE_BOUND_SECONDS,
    ProbeObservation,
    slow_walk_probe_usable,
    slow_walk_probe_verdict,
    timestamp_age_seconds,
)

pytestmark = pytest.mark.requirement("TESTINFRA-14748")

NOW = datetime(2026, 11, 13, 12, 0, 0, tzinfo=UTC)


def test_probe_within_age_bound_counts_as_fresh() -> None:
    """[if] probe age is within the bound [then] it is fresh, [else stop]."""
    ts = (NOW - timedelta(seconds=DEFAULT_AGE_BOUND_SECONDS - 1)).isoformat().replace("+00:00", "Z")
    obs = ProbeObservation(timestamp=ts)
    assert slow_walk_probe_verdict(obs, now=NOW) == "fresh"
    assert slow_walk_probe_usable(obs, now=NOW) is True


def test_probe_exceeding_age_bound_is_stale() -> None:
    """[if] probe age exceeds the bound [then] it is stale, [else stop]."""
    obs = ProbeObservation(
        timestamp=NOW.isoformat().replace("+00:00", "Z"),
        age_seconds=DEFAULT_AGE_BOUND_SECONDS + 1,
    )
    assert slow_walk_probe_verdict(obs, now=NOW) == "stale"
    assert slow_walk_probe_usable(obs, now=NOW) is False


def test_probe_without_timestamp_is_rejected() -> None:
    """[if] no probe timestamp exists [then] it is rejected, [else stop]."""
    obs = ProbeObservation(timestamp=None, age_seconds=10.0)
    assert slow_walk_probe_verdict(obs, now=NOW) == "rejected"
    assert slow_walk_probe_usable(obs, now=NOW) is False


def test_timestamp_age_seconds_parses_zulu() -> None:
    """[if] timestamp is ISO Z [then] age matches wall clock, [else stop]."""
    ts = "2026-11-13T11:59:30Z"
    assert timestamp_age_seconds(ts, now=NOW) == pytest.approx(30.0)
