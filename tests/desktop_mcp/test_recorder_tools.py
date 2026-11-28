"""SETREC-12874 acceptance through real MCP stdio and the daemon recorder routes.

[if] agents use REC lifecycle tools [then] real daemon outcomes return, [else stop].
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.opendj_cli.mcp_recorder_tools import register_recorder_tools
from apps.opendj_cli.mcp_sdk import MCPServer, ToolError
from apps.sets.recorder_service import RecorderService
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401
from tests.opendj_cli.mcp_support import (
    call_tool,
    session,
    stdio_params,
    tool_payload,
    tool_text,
)
from tests.waits import wait_for_external_state

pytestmark = pytest.mark.requirement("SETREC-12874")
SESSION_ID = "2026-11-11T22-00-00"


@pytest.fixture
def recorder(engine: Engine, tmp_path: Path) -> Iterator[RecorderService]:
    service = RecorderService(sets_root=tmp_path / "sets", db_path=tmp_path / "sets.db")
    engine.app.state.sets_recorder_service = service
    try:
        yield service
    finally:
        service.stop_owned_on_shutdown()


@pytest.fixture
def adapter(engine: Engine) -> MCPServer:
    server = MCPServer("recorder-boundary-test")
    register_recorder_tools(
        server,
        lock_path=lambda: engine.lock_path,
        tool_error=lambda body: ToolError(json.dumps(body)),
        engine_not_running=lambda error: ToolError(str(error)),
    )
    return server


def _error_document(text: str) -> dict[str, Any]:
    # The SDK adds this context to every ToolError; the JSON payload follows it.
    prefix, separator, document = text.partition(": ")
    assert prefix.startswith("Error executing tool ") and separator
    return json.loads(document)


def _error(result: Any, status_code: int) -> dict[str, Any]:
    assert result.is_error is True
    body = _error_document(tool_text(result))
    assert body["status_code"] == status_code
    return body


def _assert_finalized(service: RecorderService) -> None:
    folder = service.sets_root / SESSION_ID
    assert not (folder / "recorder.pid").exists()
    assert (folder / "manifest.json").is_file()
    actions = [
        json.loads(line)["action"] for line in (folder / "timeline.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert actions[0] == "session_start"
    assert "session_end" in actions


def _start_external(service: RecorderService, *, live: bool = False) -> subprocess.Popen[str]:
    # A genuine recorder owner, with no audio or vendor pollers. Its PID is
    # observed from the real PID file; no liveness checks or state are faked.
    script = """
import sys
from pathlib import Path
from apps.sets.record import start, RecorderConfig
from apps.sets.state import SetsState
start(session_id=sys.argv[3], config=RecorderConfig(sources=(), capture_disabled=True),
      sets_root=Path(sys.argv[1]), state=SetsState(db_path=Path(sys.argv[2])))
print('ready', flush=True)
Path(sys.argv[1], 'owner-ready').write_text('ready', encoding='utf-8')
if sys.argv[4] == 'live':
    sys.stdin.readline()
"""
    return subprocess.Popen(
        [
            sys.executable,
            "-c",
            script,
            str(service.sets_root),
            str(service.db_path),
            SESSION_ID,
            "live" if live else "stale",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def test_recorder_tool_schemas(engine: Engine) -> None:
    """[if] MCP lists recorder tools [then] typed lifecycle contracts appear, [else stop]."""

    async def check() -> None:
        async with session(stdio_params(engine.lock_path)) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        for name in ("recorder_status", "recorder_start", "recorder_stop", "recorder_recover"):
            assert name in tools
            assert tools[name].annotations.read_only_hint is (name == "recorder_status")
            if name != "recorder_status":
                assert tools[name].annotations.destructive_hint is False
        start = tools["recorder_start"].input_schema
        assert start["required"] == ["source"]
        assert set(start["properties"]["source"]["enum"]) == {"master", "loopback", "external", "none"}
        assert tools["recorder_stop"].input_schema["required"] == ["session_id"]
        recover = tools["recorder_recover"].input_schema
        assert set(recover["required"]) == {"session_id", "expected_pid"}
        assert recover["properties"]["expected_pid"]["exclusiveMinimum"] == 0
        assert recover["properties"]["session_id"]["pattern"]

    asyncio.run(check())


def test_recorder_status_matches_daemon(engine: Engine, recorder: RecorderService) -> None:
    """[if] MCP reads recorder status [then] the complete daemon document returns, [else stop]."""
    response = httpx.get(f"{engine.base_url}/api/sets/recorder", timeout=5)
    response.raise_for_status()
    result = call_tool(engine.lock_path, "recorder_status", {})
    assert result.is_error is False
    assert tool_payload(result) == response.json()
    assert tool_payload(result)["recordings_dir"] == str(recorder.sets_root)


def test_recorder_start_stop(engine: Engine, recorder: RecorderService) -> None:
    """[if] MCP starts and stops REC [then] the real session is finalized, [else stop]."""

    async def check() -> None:
        async with session(stdio_params(engine.lock_path)) as client:
            arguments = {"source": "none", "session_id": SESSION_ID, "sources": []}
            result = await client.call_tool("recorder_start", arguments)
            assert result.is_error is False
            started = tool_payload(result)
            assert started["active"] is True and started["owned"] is True
            assert started["session_id"] == SESSION_ID
            assert started["capture_source"] == "none" and started["capture"] == "none"
            active = tool_payload(await client.call_tool("recorder_status", {}))
            assert active["pid"] == started["pid"]
            assert active["active"] is True
            duplicate = _error(await client.call_tool("recorder_start", arguments), 409)
            assert duplicate["detail"] == f"session {SESSION_ID} is already recording"
            live = _error(
                await client.call_tool("recorder_recover", {"session_id": SESSION_ID, "expected_pid": started["pid"]}),
                409,
            )
            assert live["detail"] == "the HTTP-owned recorder is still active"
            stopped = await client.call_tool("recorder_stop", {"session_id": SESSION_ID})
            assert stopped.is_error is False
            assert tool_payload(stopped)["active"] is False

    asyncio.run(check())
    _assert_finalized(recorder)


def test_recorder_stale_recovery(engine: Engine, recorder: RecorderService) -> None:
    """[if] MCP recovers a dead owner [then] its real session is finalized, [else stop]."""
    child = _start_external(recorder)
    try:
        stdout, stderr = child.communicate(timeout=15)
    finally:
        if child.poll() is None:
            child.kill()
            child.communicate(timeout=15)
    assert child.returncode == 0, (stdout, stderr)
    status = tool_payload(call_tool(engine.lock_path, "recorder_status", {}))
    assert status["recoverable"] is True and status["pid"] == child.pid
    mismatch = _error(
        call_tool(engine.lock_path, "recorder_recover", {"session_id": SESSION_ID, "expected_pid": child.pid + 1}), 409
    )
    assert mismatch["detail"] == "recorder ownership changed; refresh before recovery"
    assert (recorder.sets_root / SESSION_ID / "recorder.pid").exists()
    recovered = call_tool(
        engine.lock_path, "recorder_recover", {"session_id": SESSION_ID, "expected_pid": status["pid"]}
    )
    assert recovered.is_error is False
    assert tool_payload(recovered)["active"] is False
    _assert_finalized(recorder)


def test_recorder_live_external_recovery_refused(engine: Engine, recorder: RecorderService) -> None:
    """[if] an external recorder is live [then] MCP recovery preserves it, [else stop]."""
    child = _start_external(recorder, live=True)
    try:
        wait_for_external_state(
            lambda: (recorder.sets_root / "owner-ready").exists() or child.poll() is not None,
            what="external recorder readiness",
            guard_s=15,
        )
        assert child.poll() is None
        refused = _error(
            call_tool(engine.lock_path, "recorder_recover", {"session_id": SESSION_ID, "expected_pid": child.pid}), 409
        )
        assert refused["detail"] == f"recorder process {child.pid} is still running"
        assert (recorder.sets_root / SESSION_ID / "recorder.pid").exists()
    finally:
        try:
            child.communicate("exit\n", timeout=15)
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=15)
    assert child.returncode == 0
    result = call_tool(engine.lock_path, "recorder_recover", {"session_id": SESSION_ID, "expected_pid": child.pid})
    assert result.is_error is False
    _assert_finalized(recorder)


@pytest.mark.parametrize(
    "arguments,status_code",
    [
        ({"source": "none", "ffmpeg_device_idx": 0, "sources": []}, 422),
        ({"source": "master", "sources": []}, 503),
    ],
)
def test_recorder_daemon_refusals(
    engine: Engine, recorder: RecorderService, arguments: dict[str, Any], status_code: int
) -> None:
    """[if] REC refuses a request [then] MCP retains its status and full detail, [else stop]."""
    response = httpx.post(f"{engine.base_url}/api/sets/recorder/start", json=arguments, timeout=5)
    assert response.status_code == status_code
    error = _error(call_tool(engine.lock_path, "recorder_start", arguments), status_code)
    assert error == {"error": f"http_{status_code}", "status_code": status_code, "detail": response.json()["detail"]}
    assert recorder.status()["active"] is False


def test_recorder_missing_engine(tmp_path: Path) -> None:
    """[if] no daemon lock exists [then] recorder tools report engine_not_running, [else stop]."""
    result = call_tool(tmp_path / "missing.lock", "recorder_status", {})
    assert result.is_error is True
    assert _error_document(tool_text(result))["error"] == "engine_not_running"


@pytest.mark.parametrize(
    "tool,arguments",
    [
        ("recorder_stop", {"session_id": "../start"}),
        ("recorder_recover", {"session_id": SESSION_ID, "expected_pid": 0}),
        ("recorder_start", {"source": "guessed"}),
        ("recorder_start", {"source": "external", "ffmpeg_device_idx": -1}),
    ],
)
def test_recorder_invalid_arguments(
    engine: Engine, recorder: RecorderService, tool: str, arguments: dict[str, Any]
) -> None:
    """[if] lifecycle arguments are unsafe [then] MCP refuses before dispatch, [else stop]."""
    result = call_tool(engine.lock_path, tool, arguments)
    assert result.is_error is True
    assert recorder.status()["active"] is False


@pytest.mark.parametrize("detail", [False, None, "", [], {"code": "recorder_refused", "nested": [1, 2]}])
def test_adapter_preserves_error_details(adapter: MCPServer, monkeypatch: pytest.MonkeyPatch, detail: Any) -> None:
    """[if] HTTP detail is empty or structured [then] the adapter preserves it, [else stop]."""

    # Boundary coverage only: the real stdio lifecycle tests above supply release evidence.
    def respond(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"detail": detail})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    with pytest.raises(ToolError) as error:
        asyncio.run(adapter.call_tool("recorder_status", {}))
    body = _error_document(str(error.value))
    assert body["detail"] == detail
    assert body["status_code"] == 409
    assert body["error"] == ("recorder_refused" if isinstance(detail, dict) else "http_409")


@pytest.mark.parametrize(
    "status_code,content,code",
    [
        (502, b"upstream unavailable", "http_502"),
        (502, b"\xff", "http_502"),
        (200, b"not JSON", "invalid_response"),
        (200, b"\xff", "invalid_response"),
        (200, b"[]", "invalid_response"),
    ],
)
def test_adapter_non_json_responses(
    adapter: MCPServer, monkeypatch: pytest.MonkeyPatch, status_code: int, content: bytes, code: str
) -> None:
    """[if] HTTP returns invalid protocol data [then] the adapter fails explicitly, [else stop]."""

    def respond(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, content=content)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    with pytest.raises(ToolError) as error:
        asyncio.run(adapter.call_tool("recorder_status", {}))
    body = _error_document(str(error.value))
    assert body["error"] == code and body["status_code"] == status_code
    if status_code == 502:
        assert body["detail"] == content.decode(errors="replace")


def test_adapter_transport_failure(adapter: MCPServer, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the daemon connection fails [then] MCP reports engine_unreachable, [else stop]."""

    def unreachable(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", unreachable)
    with pytest.raises(ToolError) as error:
        asyncio.run(adapter.call_tool("recorder_status", {}))
    assert _error_document(str(error.value)) == {"error": "engine_unreachable", "message": "connection refused"}


@pytest.mark.parametrize(
    "arguments",
    [
        {"source": "none"},
        {"source": "external", "ffmpeg_device_idx": 0, "sources": []},
    ],
)
def test_adapter_start_payload(adapter: MCPServer, monkeypatch: pytest.MonkeyPatch, arguments: dict[str, Any]) -> None:
    """[if] start has absent or zero arguments [then] only explicit values are sent, [else stop]."""
    requests: list[httpx.Request] = []

    def respond(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(201, json={"active": True})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    asyncio.run(adapter.call_tool("recorder_start", arguments))
    assert len(requests) == 1
    assert requests[0].method == "POST"
    assert requests[0].url.path == "/api/sets/recorder/start"
    assert json.loads(requests[0].content) == arguments
    assert requests[0].extensions["timeout"]["read"] == 30.0
