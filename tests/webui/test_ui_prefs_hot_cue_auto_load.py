"""Issue #9769: Hot Cue Auto Load (`hot_cue_auto_load`) over HTTP, the agent's way in.

[if] GET does not default to on (today's behaviour) [then] fail, [else stop].
[if] a PUT of off does not land in ui-prefs.json and read back [then] fail, [else stop].
[if] a non-boolean value is accepted [then] fail, [else stop].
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

pytestmark = [pytest.mark.requirement("DECKCTL-16140")]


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


def test_hot_cue_auto_load_defaults_on(prefs_client: TestClient) -> None:
    """[if] a fresh install reads Hot Cue Auto Load off [then] fail, [else stop]."""
    assert prefs_client.get("/api/v1/ui-prefs").json()["hot_cue_auto_load"] is True


def test_hot_cue_auto_load_put_persists_and_reads_back(prefs_client: TestClient, tmp_path: Path) -> None:
    """[if] a PUT of off does not persist and read back [then] fail, [else stop]."""
    response = prefs_client.put("/api/v1/ui-prefs", json={"hot_cue_auto_load": False})
    assert response.status_code == 200, response.text
    on_disk = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text(encoding="utf-8"))
    assert on_disk["hot_cue_auto_load"] is False
    assert prefs_client.get("/api/v1/ui-prefs").json()["hot_cue_auto_load"] is False


@pytest.mark.parametrize("bad", [0, "no", "false"])
def test_hot_cue_auto_load_refuses_non_booleans(prefs_client: TestClient, bad: object) -> None:
    """[if] a non-boolean Hot Cue Auto Load is accepted [then] fail, [else stop]."""
    assert prefs_client.put("/api/v1/ui-prefs", json={"hot_cue_auto_load": bad}).status_code == 422
    assert prefs_client.get("/api/v1/ui-prefs").json()["hot_cue_auto_load"] is True
