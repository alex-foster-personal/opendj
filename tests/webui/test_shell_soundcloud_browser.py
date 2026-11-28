"""SC-16798: OJ's SoundCloud browser steps on the shell command bus, answered by a scripted shell client.

The shell side here is a thread that claims ``/commands/next?consumer=shell`` and posts
results, exactly as the installed page does; the Electron window is covered by
apps/desktop/electron/test/soundcloud-browser.test.ts.

[if] a SoundCloud browser step, its refusal or the staged upload stops round-tripping through the shell command bus [then] fail, [else stop].
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure
from apps.engine_core.assistant.api import ALL_TOOLS
from apps.sets.paths import joined_recording_path
from apps.webui.server.routes import commands as commands_routes
from apps.webui.server.routes import soundcloud as sc_routes
from apps.webui.server.shell_commands import install_shell_command_broker
from apps.webui.server.shell_soundcloud_browser import add_shell_soundcloud_browser_routes
from tests.sets.test_soundcloud_export import _seed_session
from tests.sets.test_split_tracks import THREE_PLAY_TIMELINE, _segment, _write_wav
from tests.soundcloud.conftest import sets_root, sets_state_db
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("SC-16798")
__all__ = ["sets_root", "sets_state_db"]

Answer = Callable[[dict[str, Any]], dict[str, Any]]


def _browsed(command: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "succeeded",
        "outcome": "browsed",
        "browser": {"kind": "browsed", "op": command["op"], "url": command.get("url"), "path": command.get("path")},
    }


class ScriptedShell:
    """Claims shell commands like the installed page and answers each with ``answer``."""

    def __init__(self, base: str, answer: Answer) -> None:
        self.base, self.answer, self.seen = base, answer, []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def __enter__(self) -> ScriptedShell:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    def _loop(self) -> None:
        with httpx.Client(base_url=self.base, timeout=5) as client:
            while not self._stop.is_set():
                body = client.get("/api/v1/commands/next", params={"consumer": "shell"}).json()
                if body is None:
                    time.sleep(0.05)
                    continue
                self.seen.append(body["command"])
                client.post(f"/api/v1/commands/{body['id']}/result", json=self.answer(body["command"]))


@pytest.fixture
def engine(sets_root: Path, sets_state_db: Path) -> Iterator[str]:
    app = FastAPI()
    install_shell_command_broker(app)
    add_shell_soundcloud_browser_routes(app)
    app.include_router(commands_routes.router, prefix="/api/v1")
    app.include_router(sc_routes.router, prefix="/api/v1")
    app.state.sets_root = sets_root
    app.state.state_db_path = str(sets_state_db)
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"), what="sc browser engine"
    )
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=15.0)


def _tool(base: str, name: str, args: dict[str, Any]) -> Any:
    spec = {tool.name: tool for tool in ALL_TOOLS}[name]
    return asyncio.run(spec.run(ToolContext(base_url=base, audible=False), args))


def test_a_snapshot_is_one_sc_browser_command_and_its_answer_comes_back(engine: str) -> None:
    with ScriptedShell(engine, _browsed) as shell:
        answer = _tool(engine, "soundcloud_browser_snapshot", {})
    assert shell.seen == [{"type": "sc-browser", "op": "snapshot", "url": None, "selector": None, "text": None}]
    assert answer["op"] == "snapshot"


def test_callers_cannot_send_set_file_an_unknown_op_or_a_plain_http_url(engine: str) -> None:
    for body in (
        {"op": "set_file", "selector": "input", "text": "/etc/passwd"},
        {"op": "eval"},
        {"op": "navigate", "url": "http://soundcloud.com/"},
        {"op": "type", "selector": "#a"},
    ):
        refused = httpx.post(f"{engine}/api/v1/shell/soundcloud-browser", json=body)
        assert refused.status_code == 422, body
    assert httpx.get(f"{engine}/api/v1/commands/next", params={"consumer": "shell"}).json() is None


def test_a_window_refusal_is_command_failed_with_the_reason(engine: str) -> None:
    def refuse(_command: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "failed",
            "outcome": "refused",
            "error": "refusing to type into a password field: the user signs in himself",
        }

    with ScriptedShell(engine, refuse), pytest.raises(ToolFailure) as caught:
        _tool(engine, "soundcloud_browser_type", {"selector": "#password", "text": "x"})
    assert caught.value.code == "command_failed" and "password field" in caught.value.message


def test_stage_upload_sends_the_joined_recording_and_answers_the_tracklist(engine: str, sets_root: Path) -> None:
    session = _seed_session(sets_root, timeline=THREE_PLAY_TIMELINE)
    joined = joined_recording_path(session, "s1")
    _write_wav(joined, [_segment("a", 3.0, 8000)])
    no_rights = httpx.post(
        f"{engine}/api/v1/shell/soundcloud-browser/stage-upload", json={"session_id": "s1", "acknowledge_rights": False}
    )
    assert no_rights.status_code == 400
    with ScriptedShell(engine, _browsed) as shell:
        staged = _tool(engine, "soundcloud_browser_stage_upload", {"session_id": "s1", "tags": ["live"]})
    assert shell.seen[0]["op"] == "set_file"
    assert shell.seen[0]["path"] == str(joined)
    assert shell.seen[0]["url"] == "https://soundcloud.com/upload"
    assert staged["staged_file"] == str(joined)
    assert staged["title"] == "Live set, Fri 17 Apr 2026"
    assert staged["description"].startswith("Tracklist:\n0:00 Artist A - Title A")
    assert staged["sharing"] == "private"
    assert "never press Save yourself" in staged["next"]


def test_a_step_with_no_shell_fails_naming_the_app_window(engine: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.webui.server import shell_commands

    monkeypatch.setattr(shell_commands, "CAPTURE_CLAIM_TTL_S", 0.2)
    with pytest.raises(ToolFailure) as caught:
        _tool(engine, "soundcloud_browser_open", {})
    assert caught.value.code == "command_failed" and "app window open" in caught.value.message
