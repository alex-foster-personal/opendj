"""Settings > Analysis ui-prefs fields (#10256): analysis_bpm_range and analysis_grid_mode."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend


@pytest.fixture
def prefs_client(tmp_path: Path) -> TestClient:
    data_dir = tmp_path / "data"
    state_path = data_dir / "state" / "state.db"
    state_db.open_rw(state_path).close()
    app = create_app(
        backend=SqliteBackend(state_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        mount_frontend=False,
        state_db_path=str(state_path),
    )
    app.state.data_dir = data_dir
    with TestClient(app) as client:
        yield client


def test_defaults_are_today(prefs_client: TestClient) -> None:
    """[if] ui-prefs has never been written [then] GET returns analysis_bpm_range 70-180 and analysis_grid_mode auto, [else stop]."""
    body = prefs_client.get("/api/v1/ui-prefs").json()
    assert body["analysis_bpm_range"] == "70-180"
    assert body["analysis_grid_mode"] == "auto"


def test_put_persists_and_get_returns_it(prefs_client: TestClient, tmp_path: Path) -> None:
    """[if] analysis_bpm_range 85-170 and analysis_grid_mode dynamic are PUT [then] GET and ui-prefs.json carry both, [else stop]."""
    response = prefs_client.put(
        "/api/v1/ui-prefs", json={"analysis_bpm_range": "85-170", "analysis_grid_mode": "dynamic"}
    )
    assert response.status_code == 200
    body = prefs_client.get("/api/v1/ui-prefs").json()
    assert (body["analysis_bpm_range"], body["analysis_grid_mode"]) == ("85-170", "dynamic")
    stored = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text(encoding="utf-8"))
    assert (stored["analysis_bpm_range"], stored["analysis_grid_mode"]) == ("85-170", "dynamic")


@pytest.mark.parametrize(
    "body", [{"analysis_bpm_range": "60-120"}, {"analysis_grid_mode": "tempo_map"}, {"analysis_bpm_range": 85}]
)
def test_an_unknown_value_is_refused(prefs_client: TestClient, body: dict) -> None:
    """[if] an Analysis pref outside its presets is PUT [then] the route answers 422 and stores nothing, [else stop]."""
    assert prefs_client.put("/api/v1/ui-prefs", json=body).status_code == 422
    assert prefs_client.get("/api/v1/ui-prefs").json()["analysis_bpm_range"] == "70-180"


def test_a_hand_edited_unknown_value_is_refused_on_read(prefs_client: TestClient, tmp_path: Path) -> None:
    """[if] ui-prefs.json was hand-edited to an unknown grid mode [then] GET answers 422 naming the key, [else stop]."""
    path = tmp_path / "data" / "state" / "ui-prefs.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"analysis_grid_mode": "tempo_map"}), encoding="utf-8")
    response = prefs_client.get("/api/v1/ui-prefs")
    assert response.status_code == 422
    assert "analysis_grid_mode" in response.text
