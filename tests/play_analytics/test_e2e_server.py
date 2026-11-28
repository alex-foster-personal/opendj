"""Pins that the play-analytics fixture host serves the app-shell routes."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from tests.play_analytics.e2e_server import create_app


def _client_error_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "client_event_id": "fixture-isolation",
        "kind": "ui-error",
        "message": "AudioWorklet is unavailable so Signalsmith cannot start",
        "name": "Error",
        "stack": "Error: AudioWorklet is unavailable\n    at createProcessor (audio.ts:42)",
        "url": "https://agentbox.example.ts.net/performance",
        "client_timestamp": "2026-08-17T09:00:00.000Z",
        "user_agent": "real-browser-user-agent",
        "secure_context": False,
        "audio_worklet_available": False,
        "context": {"source": "toast", "deck": 4},
    }
    payload.update(overrides)
    return payload


def test_harness_starts_with_temporary_events_database(tmp_path: Path) -> None:
    junk_events = tmp_path / "events.db"
    junk_events.write_bytes(b"not-a-database")
    app = create_app(tmp_path / "events.db")
    with TestClient(app) as client:
        analytics = client.get("/api/play-analytics")

    assert (tmp_path / "events.db").is_file()
    assert (tmp_path / "state" / "state.db").is_file()
    assert str(Path(app.state.data_dir)).startswith(str(tmp_path))
    assert str(Path(app.state.state_db_path)).startswith(str(tmp_path))
    assert str(Path(app.state.analysis_db_path)).startswith(str(tmp_path))
    assert analytics.status_code == 200
    summary = analytics.json()["summary"]
    assert summary["sessions"] == 2
    assert summary["plays"] == 4


def test_client_errors_endpoint_is_isolated_to_the_temporary_directory(
    tmp_path: Path,
) -> None:
    app = create_app(tmp_path / "events.db")
    payload = _client_error_payload(client_event_id="fixture-isolation-client-errors")
    with TestClient(app) as client:
        log_dir = Path(app.state.client_error_log_dir)
        assert str(log_dir).startswith(str(tmp_path))

        read_before = client.get("/api/v1/client-errors")
        assert read_before.status_code == 200

        posted = client.post("/api/v1/client-errors", json=payload)
        assert posted.status_code == 202
        assert posted.json()["stored"] is True

        error_logs = list(tmp_path.glob("webui-client-errors-*.log"))
        assert error_logs

        event_id = posted.json()["event_id"]
        read_after = client.get("/api/v1/client-errors")
        assert read_after.status_code == 200
        row = next(record for record in read_after.json() if record["event_id"] == event_id)
        assert row["message"] == payload["message"]


def test_seeded_play_analytics_endpoint_is_preserved(tmp_path: Path) -> None:
    app = create_app(tmp_path / "events.db")
    with TestClient(app) as client:
        analytics = client.get("/api/play-analytics")

    assert analytics.status_code == 200
    summary = analytics.json()["summary"]
    assert summary["sessions"] == 2
    assert summary["plays"] == 4
    assert summary["unique_tracks"] == 3


def test_fixture_host_openapi_lists_shell_routes(tmp_path: Path) -> None:
    app = create_app(tmp_path / "events.db")
    paths = app.openapi()["paths"]
    assert "/api/v1/tracks" in paths
    assert "/api/v1/playlists" in paths
    assert "/api/v1/client-errors" in paths
    assert "/api/v1/flags" in paths
    assert "/api/v1/app-update/status" in paths
