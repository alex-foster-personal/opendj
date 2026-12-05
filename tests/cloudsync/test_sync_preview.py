"""Real snapshot forecasts cannot change a production library or publish trash."""

from __future__ import annotations

import dataclasses
import hashlib
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from apps.shared.state import db as state_db
from apps.sync_hub import client, engine, health
from apps.sync_hub.client_hello import say_hello
from apps.sync_hub.client_sync_preview import forecast_reason, publish_forecast
from apps.sync_hub.sync_forecast import FORECAST_FILENAME, read_forecast
from apps.sync_hub.sync_timing import PhaseTimer
from tests.cloudsync.test_hub_sync import _seed_common_track, _sync, _TestClientTransport


def test_forecast_age_boundaries() -> None:
    now = datetime(2026, 11, 26, tzinfo=UTC)
    watermark = engine.Watermark(peer="hub")
    assert forecast_reason(watermark, restored=False, now=now) == ("first_sync", "known")
    fresh = dataclasses.replace(watermark, last_sync_at=(now - timedelta(days=6)).isoformat())
    assert forecast_reason(fresh, restored=False, now=now) is None
    stale = dataclasses.replace(fresh, last_sync_at=(now - timedelta(days=7)).isoformat())
    assert forecast_reason(stale, restored=False, now=now) == ("stale_sync", "known")
    assert forecast_reason(fresh, restored=True, now=now) == ("generation_reset", "known")
    for stamp in ("invalid", (now + timedelta(days=1)).isoformat(), "2026-11-25T00:00:00"):
        unknown = dataclasses.replace(fresh, last_sync_at=stamp)
        assert forecast_reason(unknown, restored=False, now=now) == ("unknown_age", "unknown")


def test_forecast_snapshot_leaves_library_unchanged(
    spoke_a: Path,
    spoke_b: Path,
    hub: _TestClientTransport,
) -> None:
    _seed_common_track((spoke_a,), "forecast-incoming")
    source = _sync(spoke_a, hub, "source")
    # Enroll the receiving spoke once, then forecast from a fresh pull floor.
    receiver = _sync(spoke_b, hub, "receiver")
    conn = state_db.open_rw(client.state_db_path(spoke_b))
    try:
        conn.execute("DELETE FROM tracks WHERE stable_id = ?", ("forecast-incoming",))
        before = tuple(conn.iterdump())
        watermark = engine.Watermark(peer=source.hub_machine_id)
        status = hub.get("/api/v1/sync/status", {"machine_id": receiver.machine_id})
        report = publish_forecast(
            hub,
            conn,
            spoke_b,
            receiver.machine_id,
            watermark,
            generation=status["hub_generation"],
            hub_seq=status["seq"],
            reason=("first_sync", "known"),
            previous_sync_at=None,
        )
        assert report.adds == 1
        assert report.collapses == report.held == 0
        assert report.status == "complete"
        assert tuple(conn.iterdump()) == before
        assert read_forecast(spoke_b) == report
        assert (spoke_b / FORECAST_FILENAME).is_file()
        assert report.samples["adds"][0].stable_id == "forecast-incoming"
        assert "file_path" not in str(report.to_wire())
    finally:
        conn.close()


def test_transport_failure_precedes_first_push(spoke_a: Path, hub: _TestClientTransport) -> None:
    class UnavailablePull:
        def post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
            assert not path.endswith("/push"), "pushed before forecast completed"
            return hub.post(path, payload)

        def get(self, path: str, params: Mapping[str, str | Sequence[str]]) -> dict[str, Any]:
            if path.endswith("/pull"):
                raise client.SyncTransportError("forecast pull unavailable")
            return hub.get(path, params)

    with pytest.raises(client.SyncTransportError, match="forecast pull unavailable"):
        client.run_sync(spoke_a, "http://hub.invalid", transport=UnavailablePull())


@pytest.mark.parametrize("change", ["duplicate", "limit", "moving"])
def test_paged_forecasts_bound_samples_and_qualify_movement(
    spoke_a: Path,
    spoke_b: Path,
    hub: _TestClientTransport,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    for index in range(25):
        _seed_common_track((spoke_a,), f"forecast-sample-{index}")
    _sync(spoke_a, hub, "source")
    # Keep the genuine pull pages and matcher; only orchestrate transport
    # repetition, scan bounds or a remote sequence changing across the read.
    status_calls = 0

    class ObservePages:
        def post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
            return hub.post(path, payload)

        def get(self, path: str, params: Mapping[str, str | Sequence[str]]) -> dict[str, Any]:
            nonlocal status_calls
            payload = hub.get(path, params)
            if path.endswith("/pull") and change == "duplicate":
                payload["rows"] = payload["rows"] + payload["rows"]
            if path.endswith("/status"):
                status_calls += 1
                if change == "moving" and status_calls == 2:
                    payload["seq"] += 1
            return payload

    if change == "limit":
        monkeypatch.setattr("apps.sync_hub.client_sync_preview.FORECAST_MAX_ROWS", 5)
    monkeypatch.setattr("apps.sync_hub.client_sync_preview.PULL_LIMIT", 10)
    client.run_sync(spoke_b, "http://hub.invalid", transport=ObservePages())
    report = read_forecast(spoke_b)
    assert report is not None
    assert report.status == {"duplicate": "complete", "limit": "incomplete", "moving": "moving"}[change]
    assert report.adds == (5 if change == "limit" else 25)
    assert len(report.samples["adds"]) == min(report.adds, 20)
    assert report.collapses == report.held == 0


def test_health_retains_the_forecast_after_a_failed_attempt(
    spoke_a: Path,
    hub: _TestClientTransport,
) -> None:
    client.run_sync(spoke_a, "http://hub.invalid", transport=hub)
    report = read_forecast(spoke_a)
    assert report is not None
    health.record_from_result(spoke_a, report.created_at, "http://hub.invalid", exc=RuntimeError("later failure"))
    conn = state_db.open_ro(client.state_db_path(spoke_a))
    try:
        wire = health.fleet_health(conn, spoke_a).to_wire()
        assert wire["incoming_forecast"] == report.to_wire()
        assert wire["last_run"]["outcome"] == "error"
    finally:
        conn.close()


def test_forecast_uses_real_collapse_without_touching_local_remaps(
    spoke_a: Path,
    spoke_b: Path,
    hub: _TestClientTransport,
) -> None:
    _seed_common_track((spoke_a,), "forecast-remote")
    _sync(spoke_a, hub, "sender")
    _seed_common_track((spoke_b,), "forecast-local")
    conn = state_db.open_rw(client.state_db_path(spoke_b))
    try:
        conn.execute(
            "UPDATE tracks SET content_hash = ? WHERE stable_id = ?",
            (
                hashlib.sha256(b"forecast-remote").hexdigest(),
                "forecast-local",
            ),
        )
        hello = say_hello(hub, conn, spoke_b, "receiver", PhaseTimer())
        before = tuple(conn.iterdump())
        report = publish_forecast(
            hub,
            conn,
            spoke_b,
            hello.machine_id,
            engine.Watermark(peer=hello.hub_machine_id),
            generation=hello.hub_generation,
            hub_seq=hello.hub_seq,
            reason=("first_sync", "known"),
            previous_sync_at=None,
        )
        assert report.collapses == 1
        assert report.adds == report.held == 0
        assert report.samples["collapses"][0].stable_id == "forecast-remote"
        assert tuple(conn.iterdump()) == before
    finally:
        conn.close()
