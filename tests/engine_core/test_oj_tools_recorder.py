"""OJ's recorder_status, recorder_start and recorder_stop against a real engine on loopback.

[if] recorder_stop sends a stop with nothing recording or a refused start reads as an outage [then] OJ misleads, [else stop].

Never records: the engine's ``RecorderService`` is built over a temp sets dir
with capture off and a device lister that fails the test if called, so no
ffmpeg, no audio device and nothing under the real ``data/``. ``recorder_start``
is only called with an unknown source, which the route's request model refuses
(422) before its handler, the recorder service or any device is reached. A
middleware logs every request path so a test can prove a stop was never sent.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
import uvicorn
from starlette.requests import Request
from starlette.responses import Response

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.api import ALL_TOOLS
from apps.sets.capture import InputDevice
from apps.sets.recorder_service import RecorderService
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.engine_core.oj_tool_rig import SEED_TRACKS, OjRig, seed_library
from tests.waits import start_uvicorn_in_thread


@dataclass
class RecorderRig:
    """The OJ caller, the requests the engine saw, and the temp sets dir REC owns."""

    oj: OjRig
    sets_root: Path
    paths: list[str] = field(default_factory=list)


def _no_devices() -> list[InputDevice]:
    raise AssertionError("a recorder tool test listed audio devices (ffmpeg); it must never reach a device")


@contextmanager
def _recorder_rig(tmp_path: Path) -> Iterator[RecorderRig]:
    """A loopback engine whose REC lives in ``tmp_path/sets`` with capture off."""
    db = tmp_path / "state.db"
    seed_library(db, SEED_TRACKS)
    sets_root = tmp_path / "sets"
    app = create_app(
        backend=SqliteBackend(db),
        hostname="test-host",
        state_db_path=str(db),
        mount_frontend=False,
        sets_root=sets_root,
        client_error_log_dir=tmp_path / "client-errors",
        client_event_log_dir=tmp_path / "client-events",
    )
    app.state.sets_recorder_service = RecorderService(
        sets_root=sets_root, db_path=sets_root / "sets.db", capture_enabled=False, list_devices=_no_devices
    )
    paths: list[str] = []

    @app.middleware("http")
    async def _log_path(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        paths.append(f"{request.method} {request.url.path}")
        return await call_next(request)

    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    server, thread = start_uvicorn_in_thread(config, what="the OJ recorder tool engine")
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield RecorderRig(oj=OjRig(base_url=f"http://127.0.0.1:{port}"), sets_root=sets_root, paths=paths)
    finally:
        server.should_exit = True
        thread.join(timeout=15.0)


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[RecorderRig]:
    with _recorder_rig(tmp_path) as running:
        yield running


def _stop_requests(rig: RecorderRig) -> list[str]:
    return [path for path in rig.paths if path.startswith("POST ") and path.endswith("/stop")]


def test_stop_with_nothing_recording_fails_and_sends_no_stop(rig: RecorderRig) -> None:
    """[if] nothing is recording and OJ calls recorder_stop [then] it fails nothing_recording and sends no stop, [else stop]."""
    with pytest.raises(ToolFailure) as failure:
        rig.oj.run_tool("recorder_stop", {})
    assert failure.value.code == "invalid_arguments"
    assert failure.value.message.startswith("nothing_recording: ")
    assert rig.paths == ["GET /api/sets/recorder"]
    assert _stop_requests(rig) == []


def test_status_returns_the_engine_body_unchanged(rig: RecorderRig) -> None:
    """[if] recorder_status is called [then] it answers the engine's GET /api/sets/recorder body unchanged, [else stop]."""
    result = rig.oj.run_tool("recorder_status", {})
    engine = httpx.get(f"{rig.oj.base_url}/api/sets/recorder")
    engine.raise_for_status()
    assert result == engine.json()
    assert result["active"] is False
    assert result["recordings_dir"] == str(rig.sets_root)


def test_start_with_an_unknown_source_fails_invalid_arguments(rig: RecorderRig) -> None:
    """[if] recorder_start gets an unknown source [then] the engine's 422 comes back as invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as failure:
        rig.oj.run_tool("recorder_start", {"source": "microphone"})
    assert failure.value.code == "invalid_arguments"
    assert "422" in failure.value.message
    assert "microphone" in failure.value.message
    assert rig.paths == ["POST /api/sets/recorder/start"]
    assert not rig.sets_root.exists() or not any(rig.sets_root.iterdir())


@pytest.mark.parametrize("args", [{}, {"source": " "}, {"source": "master", "device_name": 3}])
def test_start_with_bad_arguments_fails_before_any_call(rig: RecorderRig, args: dict[str, object]) -> None:
    """[if] recorder_start has no source, a blank one or a non-string device_name [then] it fails with no request, [else stop]."""
    with pytest.raises(ToolFailure) as failure:
        rig.oj.run_tool("recorder_start", args)
    assert failure.value.code == "invalid_arguments"
    assert rig.paths == []


@pytest.mark.parametrize(
    ("name", "gate"), [("recorder_status", "read"), ("recorder_start", "confirm"), ("recorder_stop", "confirm")]
)
def test_start_and_stop_are_confirm_gated_and_status_is_read(name: str, gate: str) -> None:
    """[if] recorder_start or recorder_stop is not confirm, or status is not read [then] OJ records unasked, [else stop]."""
    assert {spec.name: spec.gate for spec in ALL_TOOLS}[name] == gate
