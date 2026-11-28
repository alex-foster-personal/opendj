"""Issue #10113: TALK OVER mode and level (`mic_talkover_mode`, `mic_talkover_level_db`) over HTTP.

[if] GET does not default to normal and -18 dB [then] fail, [else stop].
[if] a PUT of advanced and -24 does not land in ui-prefs.json and read back [then] fail, [else stop].
[if] a level other than -6, -12, -18 or -24 is accepted [then] fail, [else stop].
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

pytestmark = [pytest.mark.requirement("MIXUX-15847f")]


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


def test_talkover_defaults_to_normal_at_minus_18(prefs_client: TestClient) -> None:
    """[if] a fresh install reads another talkover mode or level [then] fail, [else stop]."""
    body = prefs_client.get("/api/v1/ui-prefs").json()
    assert (body["mic_talkover_mode"], body["mic_talkover_level_db"]) == ("normal", -18)


def test_talkover_put_persists_and_reads_back(prefs_client: TestClient, tmp_path: Path) -> None:
    """[if] PUT advanced and -24 does not persist [then] fail, [else stop]."""
    response = prefs_client.put(
        "/api/v1/ui-prefs", json={"mic_talkover_mode": "advanced", "mic_talkover_level_db": -24}
    )
    assert response.status_code == 200, response.text
    on_disk = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text(encoding="utf-8"))
    assert (on_disk["mic_talkover_mode"], on_disk["mic_talkover_level_db"]) == ("advanced", -24)
    assert prefs_client.get("/api/v1/ui-prefs").json()["mic_talkover_level_db"] == -24


@pytest.mark.parametrize("body", [{"mic_talkover_level_db": -9}, {"mic_talkover_mode": "loud"}])
def test_talkover_refuses_other_values(prefs_client: TestClient, body: dict[str, object]) -> None:
    """[if] a talkover value outside its set is accepted [then] fail, [else stop]."""
    assert prefs_client.put("/api/v1/ui-prefs", json=body).status_code == 422
