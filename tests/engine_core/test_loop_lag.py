"""The engine's event-loop lag monitor names what blocks the loop (issue #14918).

Real asyncio loops, real blocking calls, real threads: the monitor under test
is never faked. The pressure route is read over HTTP.

[if] the engine loop stalls past 1 s [then] one warning names the lag and blocking frame, [else stop].
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.engine_core.app import create_app
from apps.engine_core.config import EngineConfig
from apps.shared.loop_lag import LoopLagMonitor
from apps.shared.shutdown_bound import STOP_STEPS_DEADLINE_S
from apps.webui.server.routes.performance_telemetry import router as telemetry_router

pytestmark = pytest.mark.requirement("PERF-14951")

LOGGER = "opendj.loop_lag"


def _hold_the_loop_for(seconds: float) -> None:
    """Blocks the calling thread, standing in for sync work run on the event loop."""

    time.sleep(seconds)


def _lag_warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == LOGGER and r.levelno == logging.WARNING]


def test_a_blocked_loop_logs_one_warning_naming_the_lag_and_the_frame(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """[if] a test blocks the loop for 1.5 s [then] one WARNING names the lag and frame, [else stop]."""

    async def scenario() -> None:
        monitor = LoopLagMonitor()
        monitor.start()
        await asyncio.sleep(0.3)
        _hold_the_loop_for(1.5)
        await asyncio.sleep(0.6)
        await monitor.stop()

    caplog.set_level(logging.WARNING, logger=LOGGER)
    asyncio.run(scenario())

    warnings = _lag_warnings(caplog)
    assert len(warnings) == 1, [w.getMessage() for w in warnings]
    message = warnings[0].getMessage()
    match = re.search(r"event loop blocked (\d+(?:\.\d+)?)s", message)
    assert match is not None, message
    lag = float(match.group(1))
    assert 1.0 <= lag <= 2.5, message
    assert "_hold_the_loop_for" in message, message
    assert "(event loop)" in message, message
    # Paths are trimmed to file names.
    assert "test_loop_lag.py:" in message and "/tests/engine_core/" not in message


def test_a_healthy_loop_logs_nothing_and_costs_under_a_millisecond_a_second(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """[if] the loop stays healthy for 10 s [then] nothing logs and cost < 1 ms/s, [else stop]."""

    async def scenario() -> tuple[float, int]:
        monitor = LoopLagMonitor()
        monitor.start()
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        cost = monitor.cost_fraction()
        samples = int(monitor.snapshot()["loop_lag_samples"] or 0)
        await monitor.stop()
        return cost, samples

    caplog.set_level(logging.DEBUG, logger=LOGGER)
    cost, samples = asyncio.run(scenario())

    assert [r for r in caplog.records if r.name == LOGGER] == []
    assert samples >= 30, samples
    assert cost < 0.001, f"monitor cost {cost * 1000:.3f} ms per second"


def test_the_pressure_route_reports_loop_lag_p95(tmp_path: Path) -> None:
    """[if] the pressure telemetry route is read [then] it includes loop_lag_p95_ms, [else stop]."""

    app = FastAPI()
    app.include_router(telemetry_router, prefix="/api/v1")
    with TestClient(app) as client:
        before = client.get("/api/v1/performance/telemetry/pressure")
        assert before.status_code == 200
        assert "loop_lag_p95_ms" in before.json()
        assert before.json()["loop_lag_p95_ms"] is None

        async def run_monitor() -> LoopLagMonitor:
            monitor = LoopLagMonitor(interval_s=0.02)
            monitor.start()
            await asyncio.sleep(0.3)
            await monitor.stop()
            return monitor

        app.state.loop_lag_monitor = asyncio.run(run_monitor())
        body = client.get("/api/v1/performance/telemetry/pressure").json()

    p95 = body["loop_lag_p95_ms"]
    assert isinstance(p95, (int, float)), body
    assert 0.0 <= float(p95) < 1000.0
    assert body["loop_lag_samples"] >= 5
    assert body["loop_lag_stalls"] == 0


def test_the_monitor_stops_inside_the_shutdown_bound_and_ignores_the_teardown(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """[if] the engine shuts down [then] the monitor stops in bound, logs no shutdown lag, [else stop]."""

    async def scenario() -> tuple[float, LoopLagMonitor]:
        monitor = LoopLagMonitor()
        monitor.start()
        await asyncio.sleep(0.3)
        started = time.monotonic()
        await monitor.stop()
        took = time.monotonic() - started
        # A slow teardown after the stop, as the lifespan's own stops can be.
        _hold_the_loop_for(1.5)
        await asyncio.sleep(0.3)
        return took, monitor

    caplog.set_level(logging.WARNING, logger=LOGGER)
    took, monitor = asyncio.run(scenario())

    assert took < STOP_STEPS_DEADLINE_S, took
    assert _lag_warnings(caplog) == []
    assert monitor.snapshot()["loop_lag_stalls"] == 0


def test_the_real_engine_lifespan_starts_and_stops_the_monitor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] the real engine boots then quits [then] the monitor ran and stopped, [else stop]."""

    data_dir = tmp_path / "data"
    (data_dir / "state").mkdir(parents=True)
    monkeypatch.setenv("MDT_DATA_DIR", str(data_dir))
    monkeypatch.setenv("MDT_LIBRARY_MODE", "local")
    caplog.set_level(logging.WARNING, logger=LOGGER)

    app = create_app(EngineConfig(data_dir=data_dir))
    with TestClient(app) as client:
        monitor = app.state.loop_lag_monitor
        assert isinstance(monitor, LoopLagMonitor)
        body = client.get("/api/v1/performance/telemetry/pressure").json()
        assert "loop_lag_p95_ms" in body
        watchdog = monitor._watchdog
        assert watchdog is not None and watchdog.is_alive()
        warned_while_up = len(_lag_warnings(caplog))

    assert monitor._task is None
    watchdog.join(1.0)
    assert not watchdog.is_alive()
    # The monitor stops first in the teardown, so the teardown adds no warning.
    assert len(_lag_warnings(caplog)) == warned_while_up
