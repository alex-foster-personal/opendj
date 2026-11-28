"""NOWPLAY-16837: persisted venue display settings on the remote-control API (#15742).

[if] GET /display runs on a fresh state dir [then] it answers the defaults, [else stop].
[if] PUT sends enabled true and variant strip and the app is rebuilt on the same state dir
[then] GET returns those values with the other fields unchanged, [else stop].
[if] PUT sends title_reveal sometimes [then] it answers 422 naming title_reveal and the stored file is unchanged, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from apps.shared.private_files import is_owner_only
from apps.webui.server import display_settings_store
from apps.webui.server.now_playing_display import DisplaySettings
from apps.webui.server.routes.performance_remote_control import router as remote_router

pytestmark = pytest.mark.requirement("NOWPLAY-16837")

BASE = "/api/v1/performance/remote-control"
DEFAULTS = {"enabled": False, "title_reveal": "always", "show_next": True, "variant": "poster"}


def _client(state_dir: Path) -> TestClient:
    """A fresh app on ``state_dir``: calling it twice is the app rebuilt on the same dir."""
    state_dir.mkdir(parents=True, exist_ok=True)
    db = state_dir / "state.db"
    db.touch()
    app = FastAPI()
    app.state.state_db_path = str(db)
    app.include_router(remote_router, prefix="/api/v1")
    return TestClient(app)


def _settings_file(state_dir: Path) -> Path:
    return state_dir / display_settings_store.DISPLAY_SETTINGS_FILE


# ----- routes


def test_get_on_fresh_state_dir_returns_defaults(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    response = _client(state_dir).get(f"{BASE}/display")
    assert response.status_code == 200, response.text
    assert response.json() == DEFAULTS
    assert not _settings_file(state_dir).exists(), "GET must not write the settings file"


def test_put_persists_across_app_rebuild(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    expected = {**DEFAULTS, "enabled": True, "variant": "strip"}
    put = _client(state_dir).put(f"{BASE}/display", json={"enabled": True, "variant": "strip"})
    assert put.status_code == 200, put.text
    assert put.json() == expected
    assert _client(state_dir).get(f"{BASE}/display").json() == expected


def test_put_bad_title_reveal_is_422_and_file_unchanged(tmp_path: Path) -> None:
    fresh_dir = tmp_path / "fresh"
    rejected = _client(fresh_dir).put(f"{BASE}/display", json={"title_reveal": "sometimes"})
    assert rejected.status_code == 422, rejected.text
    assert not _settings_file(fresh_dir).exists()

    state_dir = tmp_path / "state"
    client = _client(state_dir)
    assert client.put(f"{BASE}/display", json={"enabled": True}).status_code == 200
    before = _settings_file(state_dir).read_bytes()
    response = client.put(f"{BASE}/display", json={"title_reveal": "sometimes"})
    assert response.status_code == 422, response.text
    assert "title_reveal" in response.json()["detail"][0]["loc"]
    assert _settings_file(state_dir).read_bytes() == before


@pytest.mark.parametrize(
    ("body", "field"),
    [({"colour": "red"}, "colour"), ({"enabled": None}, "enabled"), ({"show_next": "yes"}, "show_next")],
)
def test_put_bad_body_is_422_naming_field(tmp_path: Path, body: dict[str, object], field: str) -> None:
    state_dir = tmp_path / "state"
    response = _client(state_dir).put(f"{BASE}/display", json=body)
    assert response.status_code == 422, response.text
    assert field in response.json()["detail"][0]["loc"]
    assert not _settings_file(state_dir).exists()


def test_malformed_file_is_500_naming_file(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    client = _client(state_dir)
    _settings_file(state_dir).write_text("{not json", encoding="utf-8")
    for response in (client.get(f"{BASE}/display"), client.put(f"{BASE}/display", json={"enabled": True})):
        assert response.status_code == 500, response.text
        assert display_settings_store.DISPLAY_SETTINGS_FILE in response.json()["detail"]
    assert _settings_file(state_dir).read_text(encoding="utf-8") == "{not json"


# ----- store


@pytest.mark.parametrize(
    "content",
    ["{not json", "[]", json.dumps({"title_reveal": "sometimes"}), json.dumps({"colour": "red"})],
)
def test_load_raises_on_malformed_file(tmp_path: Path, content: str) -> None:
    tmp_path.joinpath(display_settings_store.DISPLAY_SETTINGS_FILE).write_text(content, encoding="utf-8")
    with pytest.raises(display_settings_store.DisplaySettingsFileError, match=r"remote-display\.json"):
        display_settings_store.load(tmp_path)


def test_save_then_load_round_trips_owner_only(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    settings = DisplaySettings(enabled=True, title_reveal="after_60s", show_next=False, variant="strip")
    display_settings_store.save(state_dir, settings)
    assert display_settings_store.load(state_dir) == settings
    assert is_owner_only(_settings_file(state_dir))
    assert not _settings_file(state_dir).with_suffix(".tmp").exists()


def test_load_fills_missing_keys_with_defaults(tmp_path: Path) -> None:
    tmp_path.joinpath(display_settings_store.DISPLAY_SETTINGS_FILE).write_text('{"enabled": true}', encoding="utf-8")
    assert display_settings_store.load(tmp_path) == DisplaySettings(enabled=True)
