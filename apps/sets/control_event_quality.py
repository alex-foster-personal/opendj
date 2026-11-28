"""Section 11 quality signals for scripted set recording (``private-path-redacted``).

Event coverage: logged distinct changes over scripted changes, separately for triggers
(must be 100 %) and continuous controls after coalescing (at least 99 %).
Control timing: per-frame ``sample`` error versus scripted stamps at a supplied rate
(p95 under 5 ms, max under 20 ms).
Any ``seq`` gap fails either report.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from . import control_ids as ids
from .control_events import ControlEventV2, ControlSeqError, RawControlStamp, assert_seq_gap_free, coalesce_continuous

TRIGGER_COVERAGE_MIN: Final[float] = 100.0
CONTINUOUS_COVERAGE_MIN: Final[float] = 99.0
CONTROL_TIMING_P95_MAX_MS: Final[float] = 5.0
CONTROL_TIMING_MAX_MS: Final[float] = 20.0


class ControlEventQualityError(AssertionError):
    """A scripted session misses the section 11 event-coverage threshold."""


class ControlTimingQualityError(AssertionError):
    """A scripted session misses the section 11 control-timing threshold."""


@dataclass(frozen=True, slots=True)
class ControlEventCoverage:
    trigger_pct: float
    continuous_pct: float
    seq_gap: str | None

    @property
    def passed(self) -> bool:
        return (
            self.seq_gap is None
            and self.trigger_pct >= TRIGGER_COVERAGE_MIN
            and self.continuous_pct >= CONTINUOUS_COVERAGE_MIN
        )


def _key(control: str, sample: int, value: Any) -> tuple[str, int, str]:
    return control, sample, repr(value)


def _pct(expected: list[tuple[str, int, str]], logged: set[tuple[str, int, str]]) -> float:
    if not expected:
        return 100.0
    return 100.0 * sum(1 for key in set(expected) if key in logged) / len(set(expected))


def measure_control_event_coverage(
    scripted: Sequence[RawControlStamp], logged: Sequence[ControlEventV2], *, sample_rate: int
) -> ControlEventCoverage:
    """Compare scripted stamps (coalesced as the recorder would) with logged v2 events."""
    expected = coalesce_continuous(list(scripted), sample_rate=sample_rate)
    seen = {_key(ev.control, ev.sample, ev.value) for ev in logged}
    triggers: list[tuple[str, int, str]] = []
    continuous: list[tuple[str, int, str]] = []
    for stamp in expected:
        spec = ids.spec_for_control(stamp.control)
        bucket = continuous if stamp.kind == "set" and spec is not None and spec.continuous else triggers
        bucket.append(_key(stamp.control, stamp.sample, stamp.value))
    try:
        assert_seq_gap_free(sorted(logged, key=lambda ev: ev.seq))
        gap = None
    except ControlSeqError as exc:
        gap = str(exc)
    return ControlEventCoverage(trigger_pct=_pct(triggers, seen), continuous_pct=_pct(continuous, seen), seq_gap=gap)


def assert_control_event_coverage(
    scripted: Sequence[RawControlStamp], logged: Sequence[ControlEventV2], *, sample_rate: int
) -> ControlEventCoverage:
    """Return the coverage report, or raise with the measured figures when it fails."""
    report = measure_control_event_coverage(scripted, logged, sample_rate=sample_rate)
    if report.seq_gap is not None:
        raise ControlEventQualityError(f"control events have a seq gap: {report.seq_gap}")
    if report.trigger_pct < TRIGGER_COVERAGE_MIN:
        raise ControlEventQualityError(f"trigger coverage {report.trigger_pct:.2f}% is below {TRIGGER_COVERAGE_MIN}%")
    if report.continuous_pct < CONTINUOUS_COVERAGE_MIN:
        raise ControlEventQualityError(
            f"continuous coverage {report.continuous_pct:.2f}% is below {CONTINUOUS_COVERAGE_MIN}%"
        )
    return report


@dataclass(frozen=True, slots=True)
class ControlTimingReport:
    p95_ms: float
    max_ms: float
    seq_gap: str | None

    @property
    def passed(self) -> bool:
        return self.seq_gap is None and self.p95_ms < CONTROL_TIMING_P95_MAX_MS and self.max_ms < CONTROL_TIMING_MAX_MS


def _nearest_rank_p95_ms(errors_ms: list[float]) -> tuple[float, float]:
    if not errors_ms:
        return 0.0, 0.0
    ordered = sorted(errors_ms)
    idx = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[idx], ordered[-1]


def measure_control_timing(
    scripted: Sequence[RawControlStamp],
    logged: Sequence[ControlEventV2],
    *,
    sample_rate: int,
) -> ControlTimingReport:
    """Compare scripted stamps to logged events by index; report p95 and max timing error in ms."""
    if sample_rate <= 0:
        raise ValueError(f"sample_rate must be positive, got {sample_rate}")
    if len(scripted) != len(logged):
        raise ControlTimingQualityError(
            f"scripted and logged frame counts differ: {len(scripted)} scripted vs {len(logged)} logged"
        )
    try:
        assert_seq_gap_free(sorted(logged, key=lambda ev: ev.seq))
        gap: str | None = None
    except ControlSeqError as exc:
        gap = str(exc)
    errors_ms = [
        abs(logged_i.sample - stamp.sample) * 1000.0 / sample_rate
        for stamp, logged_i in zip(scripted, logged, strict=True)
    ]
    p95_ms, max_ms = _nearest_rank_p95_ms(errors_ms)
    return ControlTimingReport(p95_ms=p95_ms, max_ms=max_ms, seq_gap=gap)


def assert_control_timing(
    scripted: Sequence[RawControlStamp],
    logged: Sequence[ControlEventV2],
    *,
    sample_rate: int,
) -> ControlTimingReport:
    """Return the timing report, or raise with measured p95 / max when it fails."""
    report = measure_control_timing(scripted, logged, sample_rate=sample_rate)
    if report.seq_gap is not None:
        raise ControlTimingQualityError(f"control events have a seq gap: {report.seq_gap}")
    if report.p95_ms >= CONTROL_TIMING_P95_MAX_MS:
        raise ControlTimingQualityError(
            f"p95 timing error {report.p95_ms:.2f} ms exceeds {CONTROL_TIMING_P95_MAX_MS:g} ms"
        )
    if report.max_ms >= CONTROL_TIMING_MAX_MS:
        raise ControlTimingQualityError(f"max timing error {report.max_ms:.2f} ms exceeds {CONTROL_TIMING_MAX_MS:g} ms")
    return report
