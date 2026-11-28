"""Issue #9768: the deck Auto Cue Level (`deck_autocue_level`) over HTTP, the agent's way in.

[if] GET does not default to memory (today's AU rule) [then] fail, [else stop].
[if] a PUT of each rekordbox level does not land in ui-prefs.json and read back [then] fail, [else stop].
[if] a level outside memory and -36..-78 in 6 dB steps, or a null, is accepted [then] fail, [else stop].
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

pytestmark = [pytest.mark.requirement("DECKCTL-16072")]

LEVELS = ["memory", "-36", "-42", "-48", "-54", "-60", "-66", "-72", "-78"]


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


def test_auto_cue_level_defaults_to_memory(prefs_client: TestClient) -> None:
    """[if] a fresh install reads another Auto Cue Level than memory [then] fail, [else stop]."""
    assert prefs_client.get("/api/v1/ui-prefs").json()["deck_autocue_level"] == "memory"


@pytest.mark.parametrize("level", LEVELS)
def test_auto_cue_level_put_persists_and_reads_back(prefs_client: TestClient, tmp_path: Path, level: str) -> None:
    """[if] a PUT of a rekordbox Auto Cue Level does not persist and read back [then] fail, [else stop]."""
    response = prefs_client.put("/api/v1/ui-prefs", json={"deck_autocue_level": level})
    assert response.status_code == 200, response.text
    on_disk = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text(encoding="utf-8"))
    assert on_disk["deck_autocue_level"] == level
    assert prefs_client.get("/api/v1/ui-prefs").json()["deck_autocue_level"] == level


@pytest.mark.parametrize("bad", ["-30", "-84", -36, "quiet", None])
def test_auto_cue_level_refuses_other_values(prefs_client: TestClient, bad: object) -> None:
    """[if] an Auto Cue Level outside its set is accepted [then] fail, [else stop]."""
    assert prefs_client.put("/api/v1/ui-prefs", json={"deck_autocue_level": bad}).status_code == 422
    assert prefs_client.get("/api/v1/ui-prefs").json()["deck_autocue_level"] == "memory"
