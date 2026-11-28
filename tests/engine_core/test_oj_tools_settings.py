"""OJ's settings_get, ui_pref_set and playlist_undo against a real engine on loopback.

[if] ui_pref_set moves a second pref or writes an unknown key, or playlist_undo misses [then] "undo that" lies, [else stop].

The shared ``oj_tool_rig`` engine has no ``app.state.data_dir``, so its ui-prefs
would land in the real ``private-path-redacted``; this file serves its own engine over a
temp data dir and reuses the rig's seed and :class:`OjRig` caller.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
import uvicorn

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.engine_core.oj_tool_rig import SEED_TRACKS, OjRig, seed_library
from tests.waits import start_uvicorn_in_thread


@contextmanager
def _settings_rig(tmp_path: Path) -> Iterator[OjRig]:
    """A loopback engine whose ui-prefs.json lives under ``tmp_path/data/state``."""
    data_dir = tmp_path / "data"
    db = data_dir / "state" / "state.db"
    db.parent.mkdir(parents=True)
    seed_library(db, SEED_TRACKS)
    app = create_app(
        backend=SqliteBackend(db),
        hostname="test-host",
        state_db_path=str(db),
        mount_frontend=False,
        client_error_log_dir=tmp_path / "client-errors",
        client_event_log_dir=tmp_path / "client-events",
    )
    app.state.data_dir = data_dir
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    server, thread = start_uvicorn_in_thread(config, what="the OJ settings tool engine")
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield OjRig(base_url=f"http://127.0.0.1:{port}")
    finally:
        server.should_exit = True
        thread.join(timeout=15.0)


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[OjRig]:
    with _settings_rig(tmp_path) as running:
        yield running


def _prefs(rig: OjRig) -> dict[str, object]:
    response = httpx.get(f"{rig.base_url}/api/v1/ui-prefs")
    response.raise_for_status()
    return response.json()


def test_ui_pref_set_changes_only_that_key(rig: OjRig) -> None:
    """[if] OJ sets theme to light [then] theme is the only key that differs in GET /ui-prefs, [else stop]."""
    before = _prefs(rig)
    assert before["theme"] == "dark"
    result = rig.run_tool("ui_pref_set", {"key": "theme", "value": "light"})
    assert result == {"key": "theme", "before": "dark", "after": "light"}
    after = _prefs(rig)
    assert {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)} == {"theme"}


def test_unknown_key_fails_invalid_arguments_and_writes_nothing(rig: OjRig, tmp_path: Path) -> None:
    """[if] OJ sets a key the engine does not know [then] it fails invalid_arguments and no prefs file is written, [else stop]."""
    before = _prefs(rig)
    with pytest.raises(ToolFailure) as failure:
        rig.run_tool("ui_pref_set", {"key": "theme_colour", "value": "light"})
    assert failure.value.code == "invalid_arguments"
    assert "theme_colour" in failure.value.message
    assert not (tmp_path / "data" / "state" / "ui-prefs.json").exists()
    assert _prefs(rig) == before


def test_playlist_undo_after_a_rename_brings_the_old_name_back(rig: OjRig) -> None:
    """[if] a playlist is renamed and OJ calls playlist_undo [then] the playlist has its old name again, [else stop]."""
    created = httpx.post(f"{rig.base_url}/api/v1/playlists", json={"name": "Warm Up"})
    assert created.status_code == 201, created.text
    playlist_id = created.json()["playlist_id"]
    renamed = httpx.patch(
        f"{rig.base_url}/api/v1/playlists/{playlist_id}",
        json={"name": "Peak Time"},
        headers={"If-Match": created.headers["ETag"]},
    )
    assert renamed.status_code == 200, renamed.text
    result = rig.run_tool("playlist_undo", {})
    assert (result["playlist_id"], result["action"], result["name"]) == (playlist_id, "undo", "Warm Up")
    assert "items" not in result
    read = httpx.get(f"{rig.base_url}/api/v1/playlists/{playlist_id}")
    assert read.json()["name"] == "Warm Up"


def test_settings_get_narrows_to_keys_and_refuses_an_unknown_one(rig: OjRig) -> None:
    """[if] OJ reads keys=[theme] [then] only theme comes back, and an unknown key fails invalid_arguments, [else stop]."""
    assert rig.run_tool("settings_get", {"keys": ["theme"]}) == {"ui_prefs": {"theme": "dark"}}
    whole = rig.run_tool("settings_get", {})
    assert whole["ui_prefs"]["theme"] == "dark"
    assert "groups" in whole["engine_settings"]
    with pytest.raises(ToolFailure) as failure:
        rig.run_tool("settings_get", {"keys": ["nope"]})
    assert failure.value.code == "invalid_arguments"


def test_reads_are_gate_read_and_writes_are_gate_confirm(rig: OjRig) -> None:
    """[if] ui_pref_set or playlist_undo is not confirm-gated [then] OJ writes without the user's approval, [else stop]."""
    gates = {name: rig.tool(name).gate for name in ("settings_get", "ui_pref_set", "playlist_undo")}
    assert gates == {"settings_get": "read", "ui_pref_set": "confirm", "playlist_undo": "confirm"}
