"""CloudSync status says ``enabled`` only while a scheduler is actually beating.

The latent false-green this closes (critic finding, cloudsync levels map,
Fri 11 Sep 2026): ``status.read_status`` returned ``enabled=True`` whenever
``MDT_CLOUDSYNC_SCHEDULER=1`` and a hub URL were set, while nothing on main
ran a sync loop. Configuration is an intent; only a fresh heartbeat is
evidence that something is syncing.

  - [if] status reads enabled with config set and no scheduler loop [then] broken, [else stop].
  - [if] a fresh heartbeat does not flip enabled to true [then] broken, [else stop].
  - [if] a stale heartbeat still reads as running [then] broken, [else stop].
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from apps.sync_hub import config as sync_config
from apps.sync_hub import heartbeat as sync_heartbeat
from apps.sync_hub import maintenance
from apps.sync_hub import status as sync_status
from apps.sync_hub.sync_forecast import FORECAST_FILENAME, ForecastSample, IncomingForecast, write_forecast
from tests.cloudsync.cloudsync_ops_support import ops_client

pytestmark = pytest.mark.requirement("CAT-04")

_HUB = "http://hub.example.test:8686"
_NOW = datetime(2026, 9, 11, 12, 0, 0, tzinfo=UTC)


def _env_configured() -> dict[str, str]:
    return {"MDT_CLOUDSYNC_SCHEDULER": "1", "MDT_CLOUDSYNC_HUB_URL": _HUB}


def test_env_configured_without_a_loop_is_not_enabled(tmp_path: Path) -> None:
    """[if] env config alone makes status.enabled true [then] broken, [else stop]."""
    current = sync_status.read_status(tmp_path, env=_env_configured(), now=_NOW)

    assert current.configured is True
    assert current.running is False
    assert current.enabled is False
    assert current.heartbeat_at is None
    assert current.reason is not None and "not running" in current.reason


def test_file_configured_without_a_loop_is_not_enabled(tmp_path: Path) -> None:
    """[if] file config alone makes status.enabled true [then] broken, [else stop]."""
    sync_config.write_config(
        tmp_path,
        sync_config.CloudSyncConfig(enabled=True, hub_url=_HUB, machine_name=None),
    )
    current = sync_status.read_status(tmp_path, env={}, now=_NOW)

    assert (current.configured, current.running, current.enabled) == (True, False, False)
    assert current.endpoint == _HUB
    assert current.enabled_source == "file"


def test_fresh_heartbeat_makes_a_configured_machine_enabled(tmp_path: Path) -> None:
    """[if] a fresh heartbeat on a configured machine is not enabled [then] broken, [else stop]."""
    sync_heartbeat.beat(tmp_path, hub_url=_HUB, now=_NOW)
    current = sync_status.read_status(tmp_path, env=_env_configured(), now=_NOW + timedelta(seconds=1))

    assert (current.configured, current.running, current.enabled) == (True, True, True)
    assert current.reason is None
    assert current.heartbeat_at is not None


def test_stale_heartbeat_is_not_running(tmp_path: Path) -> None:
    """[if] a heartbeat past the stale bound reads as running [then] broken, [else stop]."""
    sync_heartbeat.beat(tmp_path, hub_url=_HUB, now=_NOW)
    later = _NOW + timedelta(seconds=sync_heartbeat.CFG.STALE_AFTER_S + 1)
    current = sync_status.read_status(tmp_path, env=_env_configured(), now=later)

    assert current.running is False
    assert current.enabled is False
    # The stale beat is still reported: an operator needs to see WHEN it died.
    assert current.heartbeat_at is not None


def test_heartbeat_without_configuration_is_not_enabled(tmp_path: Path) -> None:
    """[if] a leftover beat on an unconfigured machine reads enabled [then] broken, [else stop]."""
    sync_heartbeat.beat(tmp_path, hub_url=_HUB, now=_NOW)
    current = sync_status.read_status(tmp_path, env={}, now=_NOW)

    assert current.configured is False
    assert current.enabled is False
    assert current.reason == "CloudSync is not configured."


@pytest.mark.parametrize("outcome", ["ok", "error"])
def test_status_cli_and_http_preserve_overview_forecast(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], outcome: sync_status.ResultStatus
) -> None:
    """[if] a sync completes or fails [then] CLI and HTTP retain the same forecast, [else stop]."""
    # Synthesized report exercises the real persisted reader and each public surface.
    report = IncomingForecast(
        created_at=_NOW.isoformat(),
        peer=_HUB,
        generation="preview-generation",
        reason="stale_sync",
        previous_sync_at=(_NOW - timedelta(days=8)).isoformat(),
        source_pull_seq=3,
        observed_hub_seq=6,
        observed_end_seq=6,
        local_seq=2,
        status="complete",
        age_status="known",
        adds=1,
        collapses=1,
        held=1,
        samples={
            category: (ForecastSample(f"track-{category}", category, ("Artist",)),)
            for category in ("adds", "collapses", "held")
        },
    )
    write_forecast(tmp_path, report)
    sync_status.write_result(
        tmp_path,
        sync_status.SyncResult(_NOW.isoformat(), outcome, "Completed attempt", 2, 1),
    )

    code = maintenance.main(["status", "--data-dir", str(tmp_path)])
    cli = json.loads(capsys.readouterr().out)
    with ops_client(tmp_path) as http:
        overview = http.get("/api/v1/cloudsync/overview")
        status = http.get("/api/v1/cloudsync/status")

    assert code == (1 if outcome == "error" else 0)
    assert overview.status_code == status.status_code == 200
    assert cli["incoming_forecast"] == overview.json()["sync"]["incoming_forecast"] == report.to_wire()
    assert status.json()["incoming_forecast"] == cli["incoming_forecast"]


def test_status_cli_reports_no_forecast_as_null(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] no forecast has been persisted [then] status CLI reports null, [else stop]."""
    assert maintenance.main(["status", "--data-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["incoming_forecast"] is None


def test_status_cli_and_http_reject_malformed_forecast(tmp_path: Path) -> None:
    """[if] a persisted forecast is invalid [then] CLI and HTTP fail explicitly, [else stop]."""
    (tmp_path / FORECAST_FILENAME).write_text('{"adds": 1}', encoding="utf-8")
    with pytest.raises(sync_status.CloudSyncStatusError, match="forecast"):
        maintenance.main(["status", "--data-dir", str(tmp_path)])
    with ops_client(tmp_path) as http:
        overview = http.get("/api/v1/cloudsync/overview")
        status = http.get("/api/v1/cloudsync/status")
    assert overview.status_code == status.status_code == 500
    assert overview.json()["detail"]["code"] == "CLOUDSYNC_HEALTH_UNREADABLE"
    assert status.json()["detail"]["code"] == "CLOUDSYNC_STATUS_UNREADABLE"
