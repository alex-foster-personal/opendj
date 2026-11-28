"""Master click track toggles over HTTP (agent parity).

[if] wave_click_beats or wave_click_phrases is PUT [then] it persists and defaults on, [else stop].

`wave_click_beats` hides or shows the dim white MASTER beat lines and
`wave_click_phrases` the red MASTER phrase lines behind every deck waveform.
Mirrors test_ui_prefs_vocal_lane.py.
Regression lines:
- if a click key is absent from GET defaults then the rows boot wrong
- if a click key defaults off then users lose the click track silently
- if a PUT does not land in ui-prefs.json then the control is decorative
- if a non-boolean is coerced rather than refused then a typo silently hides lines
- if a PUT of one click key resets the other then controls fight
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend

pytestmark = pytest.mark.requirement("DECKUX-16566")

CLICK_KEYS = ("wave_click_beats", "wave_click_phrases")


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


def _prefs_path(tmp_path: Path) -> Path:
    return tmp_path / "data" / "state" / "ui-prefs.json"


def _disk(tmp_path: Path) -> dict[str, object]:
    return json.loads(_prefs_path(tmp_path).read_text())


@pytest.mark.parametrize("key", CLICK_KEYS)
def test_click_track_defaults_on(prefs_client: TestClient, key: str) -> None:
    """[if] ui-prefs are fetched with nothing stored [then] both click line sets are on, [else stop]."""
    r = prefs_client.get("/api/v1/ui-prefs")
    assert r.status_code == 200
    assert r.json()[key] is True


@pytest.mark.parametrize("key", CLICK_KEYS)
def test_click_track_put_round_trips(prefs_client: TestClient, tmp_path: Path, key: str) -> None:
    """[if] a PUT names a click key [then] the reply, disk and a later GET carry it, [else stop]."""
    r = prefs_client.put("/api/v1/ui-prefs", json={key: False})
    assert r.status_code == 200, r.text
    assert r.json()[key] is False
    assert _disk(tmp_path)[key] is False
    assert prefs_client.get("/api/v1/ui-prefs").json()[key] is False
    r = prefs_client.put("/api/v1/ui-prefs", json={key: True})
    assert r.json()[key] is True


def test_click_track_put_of_one_key_leaves_the_other(prefs_client: TestClient) -> None:
    """[if] a PUT names only wave_click_beats [then] wave_click_phrases keeps its value, [else stop]."""
    prefs_client.put("/api/v1/ui-prefs", json={"wave_click_phrases": False})
    r = prefs_client.put("/api/v1/ui-prefs", json={"wave_click_beats": False})
    assert r.json()["wave_click_phrases"] is False
    assert r.json()["show_vocal_lane"] is True


@pytest.mark.parametrize("key", CLICK_KEYS)
@pytest.mark.parametrize("bad", ["yes", 1])
def test_click_track_put_rejects_malformed(prefs_client: TestClient, tmp_path: Path, key: str, bad: object) -> None:
    """[if] a PUT carries a malformed click value [then] 422 and disk unchanged, [else stop]."""
    r = prefs_client.put("/api/v1/ui-prefs", json={key: bad})
    assert r.status_code == 422, r.text
    assert not _prefs_path(tmp_path).exists(), "a refused PUT must not write ui-prefs.json"


@pytest.mark.parametrize("key", CLICK_KEYS)
def test_click_track_rejects_malformed_on_disk(prefs_client: TestClient, tmp_path: Path, key: str) -> None:
    """[if] a click key on disk is malformed [then] GET returns 422 UI_PREFS_INVALID, [else stop]."""
    path = _prefs_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({key: "yes"}))
    r = prefs_client.get("/api/v1/ui-prefs")
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "UI_PREFS_INVALID"
    assert key in r.json()["detail"]["message"]
