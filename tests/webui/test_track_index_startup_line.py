"""The launch's library index says what it cost and what else ran meanwhile (PERF round 13).

[if] the first index line lacks build_s, cpu_s or busy, or a later index logs again [then] fail, [else stop].
"""

from __future__ import annotations

import logging

import pytest

from apps.shared import startup_timeline
from tests.webui.app_fixtures import client_fixture  # noqa: F401  (pytest fixtures)

pytestmark = pytest.mark.requirement("PERF-16180")


def test_the_launch_index_line_names_its_cpu_and_the_busy_threads(client, caplog: pytest.LogCaptureFixture) -> None:
    """[if] the first index is served [then] its line carries cpu_s and busy, and a second index logs nothing, [else stop]."""
    startup_timeline.reset()
    caplog.set_level(logging.INFO, logger=startup_timeline.__name__)
    assert client.get("/api/v1/tracks/index").status_code == 200
    assert client.get("/api/v1/tracks/index").status_code == 200
    lines = [r.getMessage() for r in caplog.records if "index_served" in r.getMessage()]
    assert len(lines) == 1, "if a later index logs a second index_served line then broken"
    assert " cpu_s=" in lines[0] and " build_s=" in lines[0], (
        "if the launch index line lacks build_s or cpu_s then broken"
    )
    assert " busy=" in lines[0], "if the launch index line does not name the busy threads then broken"
