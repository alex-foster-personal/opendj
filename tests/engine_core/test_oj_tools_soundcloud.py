"""SC-16793: OJ's soundcloud_* tools drive the real routes on loopback (stubbed SoundCloud host).

[if] an OJ soundcloud tool misses its gate or its route [then] fail, [else stop].
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import uvicorn
from fastapi import FastAPI

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure
from apps.engine_core.assistant.api import ALL_TOOLS
from apps.sets.paths import joined_recording_path
from apps.soundcloud.http import SettingsFile, SoundcloudService
from apps.webui.server.routes import soundcloud as sc_routes
from tests.sets.test_soundcloud_export import _seed_session
from tests.sets.test_split_tracks import THREE_PLAY_TIMELINE, _segment, _write_wav
from tests.soundcloud.conftest import sets_root, sets_state_db
from tests.soundcloud.sc_stub import CLIENT_ID, CLIENT_SECRET, MemoryStore, StubState, soundcloud_stub
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("SC-16793")
__all__ = ["sets_root", "sets_state_db"]


def _run(base_url: str, name: str, args: dict[str, Any]) -> Any:
    spec = {tool.name: tool for tool in ALL_TOOLS}[name]
    return asyncio.run(spec.run(ToolContext(base_url=base_url, audible=False), args))


@pytest.fixture
def engine(tmp_path: Path, sets_root: Path, sets_state_db: Path) -> Iterator[tuple[str, SoundcloudService, StubState]]:
    with soundcloud_stub() as (endpoints, stub):
        service = SoundcloudService(SettingsFile(tmp_path / "sc.json"), MemoryStore(), endpoints=endpoints, environ={})
        app = FastAPI()
        app.include_router(sc_routes.router, prefix="/api/v1")
        app.state.soundcloud_service = service
        app.state.sets_root = sets_root
        app.state.state_db_path = str(sets_state_db)
        server, thread = start_uvicorn_in_thread(
            uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"), what="soundcloud engine"
        )
        port = server.servers[0].sockets[0].getsockname()[1]
        try:
            yield f"http://127.0.0.1:{port}", service, stub
        finally:
            server.should_exit = True
            thread.join(timeout=15.0)


def _sign_in(service: SoundcloudService, stub: StubState) -> None:
    service.set_app(client_id=CLIENT_ID, client_secret=CLIENT_SECRET, redirect_uri="https://opendj.example/cb")
    query = parse_qs(urlsplit(service.start_sign_in()).query)
    stub.codes["c"] = query["code_challenge"][0]
    service.finish_sign_in(code="c", state=query["state"][0])


def test_tools_are_registered_with_the_right_gates() -> None:
    gates = {tool.name: tool.gate for tool in ALL_TOOLS if tool.name.startswith("soundcloud_")}
    assert gates["soundcloud_status"] == "read"
    assert gates["soundcloud_tracks"] == "read"
    assert gates["soundcloud_upload_status"] == "read"
    assert gates["soundcloud_upload_set"] == "confirm"
    assert gates["soundcloud_sign_in"] == "confirm"


def test_status_then_upload_a_set_and_list_it(
    engine: tuple[str, SoundcloudService, StubState], sets_root: Path
) -> None:
    base, service, stub = engine
    assert _run(base, "soundcloud_status", {})["configured"] is False
    _sign_in(service, stub)
    session = _seed_session(sets_root, timeline=THREE_PLAY_TIMELINE)
    _write_wav(joined_recording_path(session, "s1"), [_segment("a", 3.0, 8000)])
    started = _run(base, "soundcloud_upload_set", {"session_id": "s1", "title": "Friday warm-up", "tags": ["house"]})
    deadline = time.monotonic() + 20
    current = started
    while current["state"] not in ("succeeded", "failed") and time.monotonic() < deadline:
        time.sleep(0.05)
        current = _run(base, "soundcloud_upload_status", {"upload_id": started["upload_id"]})
    assert current["state"] == "succeeded", current["error"]
    assert stub.uploads[0]["title"] == "Friday warm-up"
    listed = _run(base, "soundcloud_tracks", {"limit": 5})
    assert listed["source"] == "api"
    assert listed["tracks"][0]["permalink_url"] == current["permalink_url"]
    assert "playback_count" in listed["tracks"][0]


def test_bad_arguments_fail_before_any_request(engine: tuple[str, SoundcloudService, StubState]) -> None:
    base, _service, stub = engine
    with pytest.raises(ToolFailure) as caught:
        _run(base, "soundcloud_upload_set", {"session_id": "s1", "sharing": "friends"})
    assert caught.value.code == "invalid_arguments"
    with pytest.raises(ToolFailure) as caught:
        _run(base, "soundcloud_upload_set", {"session_id": "s1", "tags": "house"})
    assert caught.value.code == "invalid_arguments"
    assert stub.uploads == []


def test_tracks_without_sign_in_is_an_engine_error_naming_401(engine: tuple[str, SoundcloudService, StubState]) -> None:
    base, service, _stub = engine
    service.set_app(client_id=CLIENT_ID, client_secret=CLIENT_SECRET, redirect_uri="https://opendj.example/cb")
    with pytest.raises(ToolFailure) as caught:
        _run(base, "soundcloud_tracks", {})
    assert caught.value.code == "engine_error" and "401" in caught.value.message
