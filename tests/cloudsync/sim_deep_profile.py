"""Bounded progress sampling for the CloudSync deep property profile (issues #7173, #11493).

The deep profile keeps 5000 examples and 30 stateful steps per example. Campaign
runners kill the process group at 900 seconds without a completed pytest result.
This module records wall clock, example and rule counts, and hypothesis phase
durations while the real simulation runs, without changing profile settings.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from hypothesis import settings as hypothesis_settings
from hypothesis._settings import Phase
from hypothesis.statistics import collector as statistics_collector

PROFILE_ENV: str = "MDT_CLOUDSYNC_SIM_PROFILE"
DEEP_PROFILE: str = "deep"
PROGRESS_PATH_ENV: str = "MDT_CLOUDSYNC_SIM_PROGRESS_PATH"
ENVELOPE_SECONDS: float = 900.0
SAMPLE_INTERVAL_SECONDS: float = 30.0

EXPECTED_MAX_EXAMPLES: int = 5000
EXPECTED_STATEFUL_STEP_COUNT: int = 30

FinishStatus = Literal["completed", "failed", "timeout", "interrupted"]


class DeepSimEnvelopeExceeded(RuntimeError):
    """The deep profile hit the campaign envelope without a legitimate pass."""


@dataclass(frozen=True)
class DeepSettingsFingerprint:
    max_examples: int
    stateful_step_count: int
    deadline: int | None
    derandomize: bool

    @classmethod
    def from_settings(cls, profile: hypothesis_settings) -> DeepSettingsFingerprint:
        return cls(
            max_examples=profile.max_examples,
            stateful_step_count=profile.stateful_step_count,
            deadline=profile.deadline,
            derandomize=profile.derandomize,
        )


def deep_profile_selected() -> bool:
    return os.environ.get(PROFILE_ENV, "ci") == DEEP_PROFILE


def assert_deep_settings_unchanged(profile: hypothesis_settings) -> None:
    """Refuse to run if the deep profile knobs were relaxed for the campaign."""
    fp = DeepSettingsFingerprint.from_settings(profile)
    assert fp.max_examples == EXPECTED_MAX_EXAMPLES, (
        f"deep profile max_examples must stay {EXPECTED_MAX_EXAMPLES}, got {fp.max_examples}"
    )
    assert fp.stateful_step_count == EXPECTED_STATEFUL_STEP_COUNT, (
        f"deep profile stateful_step_count must stay {EXPECTED_STATEFUL_STEP_COUNT}, got {fp.stateful_step_count}"
    )
    assert fp.deadline is None, f"deep profile deadline must stay None, got {fp.deadline}"
    assert fp.derandomize is False, "deep profile must remain randomized"


def resolve_progress_path() -> Path:
    raw = os.environ.get(PROGRESS_PATH_ENV)
    if raw:
        return Path(raw)
    pid = os.getpid()
    return Path(tempfile.gettempdir()) / f"cloudsync-deep-sim-progress-{pid}.jsonl"


@dataclass
class ProgressSample:
    wall_seconds: float
    kind: str
    examples_completed: int
    rules_executed: int
    last_rule: str | None
    hypothesis_phase: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class DeepSimDiagnostics:
    """Thread-backed JSONL sampler for one deep-profile property run."""

    _active: DeepSimDiagnostics | None = None

    def __init__(self, path: Path) -> None:
        self.path = path
        self._t0 = time.monotonic()
        self._examples = 0
        self._rules = 0
        self._last_rule: str | None = None
        self._phase: str | None = "generate"
        self._samples: list[ProgressSample] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._stats: list[dict[str, Any]] = []
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @classmethod
    def start(cls) -> DeepSimDiagnostics:
        diag = cls(resolve_progress_path())
        cls._active = diag
        diag._thread = threading.Thread(target=diag._interval_loop, name="cloudsync-deep-sim-sampler", daemon=True)
        diag._thread.start()
        statistics_collector.value = diag._record_statistics
        diag._write_sample("start", hypothesis_phase="generate")
        return diag

    @classmethod
    def active(cls) -> DeepSimDiagnostics | None:
        return cls._active

    def note_rule(self, label: str) -> None:
        with self._lock:
            self._rules += 1
            self._last_rule = label

    def note_example_finished(self) -> None:
        with self._lock:
            self._examples += 1
        self._write_sample("example", hypothesis_phase=self._phase)

    @property
    def sample_count(self) -> int:
        with self._lock:
            return len(self._samples)

    def set_hypothesis_phase(self, phase: str) -> None:
        with self._lock:
            self._phase = phase

    def finish(self, status: FinishStatus, *, error: str | None = None) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        last_stats = self._stats[-1] if self._stats else {}
        split = _phase_duration_split(last_stats or None)
        payload = {
            "status": status,
            "envelope_seconds": ENVELOPE_SECONDS,
            "wall_seconds": time.monotonic() - self._t0,
            "examples_completed": self._examples,
            "rules_executed": self._rules,
            "last_rule": self._last_rule,
            "generate_phase_seconds": split.get("generate"),
            "shrink_phase_seconds": split.get("shrink"),
            "hypothesis_stopped_because": last_stats.get("stopped-because"),
            "error": error,
            "samples_written": len(self._samples),
        }
        self._append_line({"record": "summary", **payload})
        statistics_collector.value = None
        if self._active is self:
            type(self)._active = None
        if status == "timeout":
            raise DeepSimEnvelopeExceeded(
                f"deep CloudSync sim exceeded the {ENVELOPE_SECONDS:.0f}s envelope "
                f"after {payload['examples_completed']} examples; see {self.path}"
            )
        if status != "completed":
            return
        if not self._samples:
            raise AssertionError(f"deep profile finished without progress samples at {self.path}")

    def _record_statistics(self, stats_dict: dict[str, Any]) -> None:
        self._stats.append(stats_dict)

    def _interval_loop(self) -> None:
        next_due = self._t0 + SAMPLE_INTERVAL_SECONDS
        while not self._stop.wait(timeout=0.5):
            now = time.monotonic()
            if now >= self._t0 + ENVELOPE_SECONDS:
                self._write_sample("envelope", hypothesis_phase=self._phase, extra={"envelope_reached": True})
                return
            if now >= next_due:
                self._write_sample("interval", hypothesis_phase=self._phase)
                next_due += SAMPLE_INTERVAL_SECONDS

    def _write_sample(self, kind: str, *, hypothesis_phase: str | None, extra: dict[str, Any] | None = None) -> None:
        with self._lock:
            sample = ProgressSample(
                wall_seconds=time.monotonic() - self._t0,
                kind=kind,
                examples_completed=self._examples,
                rules_executed=self._rules,
                last_rule=self._last_rule,
                hypothesis_phase=hypothesis_phase,
                extra=extra or {},
            )
            self._samples.append(sample)
        self._append_line({"record": "sample", **asdict(sample)})

    def _append_line(self, payload: dict[str, Any]) -> None:
        line = json.dumps(payload, sort_keys=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        print(f"cloudsync-deep-sim: {line}", file=sys.stderr, flush=True)


def _phase_duration_split(stats: dict[str, Any] | None) -> dict[str, float]:
    if not stats:
        return {}
    out: dict[str, float] = {}
    for phase in (p.name for p in list(Phase)[1:]):
        block = stats.get(f"{phase}-phase")
        if isinstance(block, dict) and "duration-seconds" in block:
            out[phase] = float(block["duration-seconds"])
    return out


__all__ = [
    "DEEP_PROFILE",
    "ENVELOPE_SECONDS",
    "DeepSimDiagnostics",
    "DeepSimEnvelopeExceeded",
    "assert_deep_settings_unchanged",
    "deep_profile_selected",
]
