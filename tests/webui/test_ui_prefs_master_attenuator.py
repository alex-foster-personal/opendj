"""Issue #10098: the master attenuator (`master_attenuator_db`) over HTTP.

[if] GET has no master_attenuator_db or it is not 0 by default [then] fail, [else stop].
[if] a PUT of -12 does not land in ui-prefs.json and read back [then] fail, [else stop].
[if] a value other than 0, -6 or -12 is accepted [then] fail, [else stop].
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend

pytestmark = [pytest.mark.requirement("MIXUX-15847d")]

KEY = "master_attenuator_db"


@pytest.fixture
def prefs_client(tmp_path: Path) -> Iterator[TestClient]:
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


def test_master_attenuator_defaults_to_0_db(prefs_client: TestClient) -> None:
    """[if] a fresh install reads an attenuator other than 0 dB [then] fail, [else stop]."""
    assert prefs_client.get("/api/v1/ui-prefs").json()[KEY] == 0


def test_master_attenuator_put_persists_and_reads_back(prefs_client: TestClient, tmp_path: Path) -> None:
    """[if] PUT -12 does not persist or disturbs master_mono [then] fail, [else stop]."""
    response = prefs_client.put("/api/v1/ui-prefs", json={KEY: -12})
    assert response.status_code == 200, response.text
    assert response.json()[KEY] == -12
    on_disk = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text(encoding="utf-8"))
    assert on_disk[KEY] == -12
    assert prefs_client.get("/api/v1/ui-prefs").json()["master_mono"] is False
    assert prefs_client.put("/api/v1/ui-prefs", json={KEY: 0}).json()[KEY] == 0


@pytest.mark.parametrize("bad", [-3, 6, "-6", True])
def test_master_attenuator_refuses_other_values(prefs_client: TestClient, bad: object) -> None:
    """[if] a value outside 0, -6 and -12 is accepted [then] fail, [else stop]."""
    assert prefs_client.put("/api/v1/ui-prefs", json={KEY: bad}).status_code == 422
