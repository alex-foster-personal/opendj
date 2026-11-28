"""Start-up timeline lines: one per milestone per process, stamped since engine start.

[if] a milestone logs twice, or its line lacks the seconds since start or its detail [then] these tests fail, [else stop].
"""

from __future__ import annotations

import logging

import pytest

from apps.shared import startup_timeline

pytestmark = pytest.mark.requirement("PERF-15700")


@pytest.fixture(autouse=True)
def _fresh() -> None:
    startup_timeline.reset()


def test_a_milestone_logs_once(caplog: pytest.LogCaptureFixture) -> None:
    """[if] a milestone is marked twice in one process [then] one line is logged, [else stop]."""
    caplog.set_level(logging.INFO, logger=startup_timeline.__name__)
    assert startup_timeline.mark("index_served", status=304) is True
    assert startup_timeline.mark("index_served", status=200) is False
    lines = [r.getMessage() for r in caplog.records if "index_served" in r.getMessage()]
    assert len(lines) == 1, "if index_served is marked twice then broken: it logged twice"


def test_the_line_carries_seconds_since_start_and_detail(caplog: pytest.LogCaptureFixture, monkeypatch) -> None:
    """[if] a milestone is marked [then] its line carries the seconds since start and every detail, [else stop]."""
    caplog.set_level(logging.INFO, logger=startup_timeline.__name__)
    monkeypatch.setattr(startup_timeline, "PROCESS_STARTED_AT", startup_timeline.time.time() - 12.0)
    startup_timeline.mark("sampler_first_listing", build_s="3.4", slots=200)
    (line,) = [r.getMessage() for r in caplog.records]
    assert "sampler_first_listing at 12." in line, "if a milestone line lacks seconds since start then broken"
    assert "build_s=3.4" in line and "slots=200" in line, "if a milestone line drops its detail then broken"
