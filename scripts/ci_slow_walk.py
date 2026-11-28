"""Bound slow-walk health probe age for test-infra gates.

A slow GET /processes walk can return while the native probe sample attached to
the body is already past its freshness window. Decisions that merge probe
footprints must use only observations whose timestamp is still inside the
configured age bound (the same contract as
apps/webui/server/routes/performance_telemetry.py).

This module is stdlib-only so CI can import it before project deps install.

Requirements:
  ✔︎ 🎯 R1 fresh observations count as current.
    [if] a probe result is within the age bound [then ⛔️] it is treated as stale.
  ✔︎ 🎯 R2 aged observations are rejected.
    [if] a probe result exceeds the age bound [then ⛔️] it is treated as current.
  ✔︎ 🎯 R3 missing timestamps are rejected.
    [if] no probe timestamp exists [then ⛔️] the observation is treated as current.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

# Match performance_telemetry.FRESH_PROCESS_SAMPLE_SECONDS and
# FUTURE_PROCESS_SAMPLE_SKEW_SECONDS so CI and the engine agree.
DEFAULT_AGE_BOUND_SECONDS = 45.0
DEFAULT_FUTURE_SKEW_SECONDS = 5.0

ProbeVerdict = Literal["fresh", "stale", "rejected"]


@dataclass(frozen=True)
class SlowWalkProbeConfig:
    age_bound_s: float = DEFAULT_AGE_BOUND_SECONDS
    future_skew_s: float = DEFAULT_FUTURE_SKEW_SECONDS


@dataclass(frozen=True)
class ProbeObservation:
    """One native probe row or /processes age fields the slow-walk gate may read."""

    timestamp: str | None
    age_seconds: float | None = None


def timestamp_age_seconds(value: object, *, now: datetime) -> float | None:
    """Wall-clock age of an ISO-8601 probe timestamp; mirrors _timestamp_age_seconds."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    anchor = now if now.tzinfo is not None else now.replace(tzinfo=UTC)
    return (anchor - parsed.astimezone(UTC)).total_seconds()


def _resolve_age(observation: ProbeObservation, *, now: datetime) -> float | None:
    if observation.age_seconds is not None and isinstance(observation.age_seconds, (int, float)):
        return float(observation.age_seconds)
    if observation.timestamp is None:
        return None
    return timestamp_age_seconds(observation.timestamp, now=now)


def slow_walk_probe_verdict(
    observation: ProbeObservation | None,
    config: SlowWalkProbeConfig | None = None,
    *,
    now: datetime | None = None,
) -> ProbeVerdict:
    """Whether a slow-walk decision may treat this probe observation as current."""
    if observation is None:
        return "rejected"
    if observation.timestamp is None:
        return "rejected"
    anchor = now if now is not None else datetime.now(UTC)
    age = _resolve_age(observation, now=anchor)
    if age is None:
        return "stale"
    cfg = config or SlowWalkProbeConfig()
    if age > cfg.age_bound_s or age < -cfg.future_skew_s:
        return "stale"
    return "fresh"


def slow_walk_probe_usable(
    observation: ProbeObservation | None,
    config: SlowWalkProbeConfig | None = None,
    *,
    now: datetime | None = None,
) -> bool:
    """True only when slow_walk_probe_verdict is fresh."""
    return slow_walk_probe_verdict(observation, config, now=now) == "fresh"
