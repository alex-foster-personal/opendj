"""Issue #15610 (R-FOLD-2): folder chevron pins live in ui-prefs as playlist_folder_pins.

[if] the sidebar PUTs a folder pin and the app restarts [then] the pin map reads back the same, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend

pytestmark = pytest.mark.requirement("LIBORG-15999")


def _app(tmp_path: Path) -> FastAPI:
    data_dir = tmp_path / "data"
    state_path = data_dir / "state" / "state.db"
    if not state_path.exists():
        state_db.open_rw(state_path).close()
    app = create_app(
        backend=SqliteBackend(state_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        mount_frontend=False,
        state_db_path=str(state_path),
    )
    app.state.data_dir = data_dir
    return app


@pytest.fixture
def prefs_client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(_app(tmp_path)) as client:
        yield client


def test_default_is_an_empty_map(prefs_client: TestClient) -> None:
    """[if] GET lacks playlist_folder_pins before any pin [then] the sidebar has no pin map to read, [else stop]."""
    assert prefs_client.get("/api/v1/ui-prefs").json()["playlist_folder_pins"] == {}


def test_a_pin_survives_a_fresh_app_instance(prefs_client: TestClient, tmp_path: Path) -> None:
    """[if] a PUT pin map is not read back by a fresh app instance [then] the pin is lost on reload, [else stop]."""
    response = prefs_client.put("/api/v1/ui-prefs", json={"playlist_folder_pins": {"f1": True}})
    assert response.status_code == 200, response.text
    assert response.json()["playlist_folder_pins"] == {"f1": True}
    with TestClient(_app(tmp_path)) as fresh:
        assert fresh.get("/api/v1/ui-prefs").json()["playlist_folder_pins"] == {"f1": True}


@pytest.mark.parametrize("bad", ["yes", 1, None, ["f1"]])
def test_a_non_bool_pin_is_refused(prefs_client: TestClient, bad: object) -> None:
    """[if] a non-bool pin value is stored [then] the sidebar reads a pin it cannot apply, [else stop]."""
    response = prefs_client.put("/api/v1/ui-prefs", json={"playlist_folder_pins": {"f1": bad}})
    assert response.status_code == 422
    assert prefs_client.get("/api/v1/ui-prefs").json()["playlist_folder_pins"] == {}
