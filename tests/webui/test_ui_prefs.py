"""STEMPERF-11755 ui-prefs stem_row_mode field (issue #10316)."""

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


@pytest.mark.requirement("STEMPERF-11755")
def test_default_stem_row_mode_is_mute(prefs_client: TestClient) -> None:
    """[if] ui-prefs is empty [then] GET reports stem_row_mode mute, [else stop]."""
    body = prefs_client.get("/api/v1/ui-prefs").json()
    assert body["stem_row_mode"] == "mute"


@pytest.mark.requirement("STEMPERF-11755")
@pytest.mark.parametrize("value", ["solo", "mute"])
def test_put_stem_row_mode_round_trip(prefs_client: TestClient, tmp_path: Path, value: str) -> None:
    """[if] PUT sets stem_row_mode [then] GET round-trips and disk holds it, [else stop]."""
    response = prefs_client.put("/api/v1/ui-prefs", json={"stem_row_mode": value})
    assert response.status_code == 200
    assert response.json()["stem_row_mode"] == value
    body = prefs_client.get("/api/v1/ui-prefs").json()
    assert body["stem_row_mode"] == value
    prefs_path = tmp_path / "data" / "state" / "ui-prefs.json"
    on_disk = json.loads(prefs_path.read_text(encoding="utf-8"))
    assert on_disk["stem_row_mode"] == value


@pytest.mark.requirement("STEMPERF-11755")
@pytest.mark.parametrize("bad", ["SOLO", "exclusive", True, 1, ""])
def test_put_rejects_invalid_stem_row_mode(prefs_client: TestClient, bad) -> None:
    """[if] PUT sends invalid stem_row_mode [then] the route returns 422, [else stop]."""
    response = prefs_client.put("/api/v1/ui-prefs", json={"stem_row_mode": bad})
    assert response.status_code == 422


@pytest.mark.requirement("STEMPERF-11755")
def test_bad_stem_row_mode_on_disk_is_structured_422(prefs_client: TestClient, tmp_path: Path) -> None:
    """[if] stem_row_mode on disk is invalid [then] GET returns UI_PREFS_INVALID, [else stop]."""
    path = tmp_path / "data" / "state" / "ui-prefs.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"stem_row_mode": "loud"}) + "\n", encoding="utf-8")
    response = prefs_client.get("/api/v1/ui-prefs")
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "UI_PREFS_INVALID"
    assert "stem_row_mode" in detail["message"]


@pytest.mark.requirement("STEMPERF-11755")
def test_old_blob_without_stem_row_mode_defaults_mute(prefs_client: TestClient, tmp_path: Path) -> None:
    """[if] an old blob lacks stem_row_mode [then] GET still reports mute, [else stop]."""
    prefs = tmp_path / "data" / "state" / "ui-prefs.json"
    prefs.parent.mkdir(parents=True, exist_ok=True)
    prefs.write_text(json.dumps({"theme": "dark"}) + "\n", encoding="utf-8")
    body = prefs_client.get("/api/v1/ui-prefs").json()
    assert body["stem_row_mode"] == "mute"


@pytest.mark.requirement("STEMPERF-11755")
def test_stem_row_mode_put_leaves_show_stems_alone(prefs_client: TestClient) -> None:
    """[if] PUT show_stems then stem_row_mode [then] both values persist, [else stop]."""
    assert prefs_client.put("/api/v1/ui-prefs", json={"show_stems": True}).status_code == 200
    assert prefs_client.put("/api/v1/ui-prefs", json={"stem_row_mode": "solo"}).status_code == 200
    body = prefs_client.get("/api/v1/ui-prefs").json()
    assert body["show_stems"] is True
    assert body["stem_row_mode"] == "solo"
