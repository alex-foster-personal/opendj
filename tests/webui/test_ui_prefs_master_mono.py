"""Issue #10095: master output MONO (`master_mono`) over HTTP.

[if] GET has no master_mono or it defaults on [then] fail, [else stop].
[if] a PUT of true does not land in ui-prefs.json and read back [then] fail, [else stop].
[if] a non-boolean is accepted [then] fail, [else stop].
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

pytestmark = [pytest.mark.requirement("MIXUX-15847c")]

KEY = "master_mono"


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


def test_master_mono_defaults_to_stereo(prefs_client: TestClient) -> None:
    """[if] a fresh install reads master mono on [then] fail, [else stop]."""
    assert prefs_client.get("/api/v1/ui-prefs").json()[KEY] is False


def test_master_mono_put_persists_and_reads_back(prefs_client: TestClient, tmp_path: Path) -> None:
    """[if] PUT true does not persist or disturbs beat_sync_max [then] fail, [else stop]."""
    response = prefs_client.put("/api/v1/ui-prefs", json={KEY: True})
    assert response.status_code == 200, response.text
    assert response.json()[KEY] is True
    on_disk = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text(encoding="utf-8"))
    assert on_disk[KEY] is True
    assert prefs_client.get("/api/v1/ui-prefs").json()["beat_sync_max"] is True
    assert prefs_client.put("/api/v1/ui-prefs", json={KEY: False}).json()[KEY] is False


@pytest.mark.parametrize("bad", ["yes", 1, "true"])
def test_master_mono_refuses_a_non_boolean(prefs_client: TestClient, bad: object) -> None:
    """[if] a coerced non-boolean is accepted [then] fail, [else stop]."""
    assert prefs_client.put("/api/v1/ui-prefs", json={KEY: bad}).status_code == 422
