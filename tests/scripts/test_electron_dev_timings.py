"""Tests for :mod:`scripts.electron_dev_timings`, the edit-loop timings writer."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.electron_dev_timings import TimingsLog


class _FakeClock:
    """A monotonic clock that advances by a fixed step on every read."""

    def __init__(self, step_s: float) -> None:
        self.now = 100.0
        self.step_s = step_s

    def __call__(self) -> float:
        value = self.now
        self.now += self.step_s
        return value


def _lines(path: Path) -> list[dict]:
    return [json.loads(raw) for raw in path.read_text(encoding="utf-8").splitlines()]


def test_four_startup_events_are_four_ordered_lines(tmp_path: Path) -> None:
    """[if] a fake-clock TimingsLog records four startup events [then] the file holds four lines in order with non-decreasing int ms, [else stop]."""
    path = tmp_path / "timings.jsonl"
    log = TimingsLog(path, clock=_FakeClock(0.25))
    names = ["backend_healthy", "vite_ready", "shell_built", "window_loaded"]
    for name in names:
        log.event(name)

    rows = _lines(path)
    assert [row["event"] for row in rows] == names
    ms = [row["ms"] for row in rows]
    assert all(isinstance(value, int) for value in ms)
    assert ms == sorted(ms)
    assert ms == [250, 500, 750, 1000]


def test_no_path_writes_nothing(tmp_path: Path) -> None:
    """[if] the TimingsLog path is None [then] event() writes nothing and creates no file, [else stop]."""
    log = TimingsLog(None, clock=_FakeClock(1.0))
    log.event("backend_healthy")
    assert list(tmp_path.iterdir()) == []


def test_extra_fields_sit_next_to_event_and_ms(tmp_path: Path) -> None:
    """[if] event("shell_rebuild", rebuild_ms=812) is called [then] the line carries rebuild_ms 812 beside event and ms, [else stop]."""
    path = tmp_path / "timings.jsonl"
    TimingsLog(path, clock=_FakeClock(0.5)).event("shell_rebuild", rebuild_ms=812)
    assert _lines(path) == [{"event": "shell_rebuild", "ms": 500, "rebuild_ms": 812}]
