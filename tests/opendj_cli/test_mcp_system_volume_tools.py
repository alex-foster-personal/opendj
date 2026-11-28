"""MCP system_volume_get and system_volume_set: the computer's output volume for agents (issue #15571).

[if] an agent reads or sets the system volume [then] the engine receives one GET or one gated PUT on /api/v1/system/audio/volume and a refusal is a tool error, [else stop].
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from apps.opendj_cli.mcp_audio_tools import register_audio_tools
from apps.opendj_cli.mcp_safety import ENABLE_DESTRUCTIVE_ENV
from apps.opendj_cli.mcp_sdk import CallToolResult, MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error

pytestmark = pytest.mark.requirement("AGENT-16050")

VOLUME = {"volume": 35, "muted": False, "backend": "osascript"}


@dataclass
class StubEngine:
    lock: Path
    calls: list[tuple[str, str, Any]] = field(default_factory=list)
    status: int = 200
    answer: dict[str, Any] = field(default_factory=lambda: dict(VOLUME))


@pytest.fixture
def stub(tmp_path: Path) -> Iterator[StubEngine]:
    engine = StubEngine(lock=tmp_path / ".engine.lock")

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            sent = json.loads(self.rfile.read(length)) if length else None
            engine.calls.append((self.command, self.path, sent))
            payload = json.dumps(engine.answer).encode()
            self.send_response(engine.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_PUT = _answer

        def log_message(self, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    engine.lock.write_text(json.dumps({"host": "127.0.0.1", "port": server.server_address[1]}), encoding="utf-8")
    try:
        yield engine
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _server(lock: Path) -> MCPServer:
    server = MCPServer("system-volume-test")
    register_audio_tools(server, lock_path=lambda: lock, tool_error=_tool_error, engine_not_running=_engine_not_running)
    return server


def _call(server: MCPServer, tool: str, arguments: dict[str, Any] | None = None) -> CallToolResult:
    result = asyncio.run(server.call_tool(tool, arguments or {}))
    assert isinstance(result, CallToolResult)
    return result


def _error_text(server: MCPServer, tool: str, arguments: dict[str, Any]) -> str:
    with pytest.raises(ToolError) as caught:
        asyncio.run(server.call_tool(tool, arguments))
    return str(caught.value)


def _error_document(server: MCPServer, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    text = _error_text(server, tool, arguments)
    return json.loads(text[text.index("{") :])


def test_volume_get_reads_the_route_once_and_returns_the_body_read_only(stub: StubEngine) -> None:
    """[if] system_volume_get() is called against a stub engine [then] the stub receives one GET /api/v1/system/audio/volume and the tool returns {volume, muted, backend} unchanged, annotated read-only, [else stop]."""
    server = _server(stub.lock)
    result = _call(server, "system_volume_get")
    assert result.is_error is False
    assert result.structured_content == VOLUME
    assert stub.calls == [("GET", "/api/v1/system/audio/volume", None)]
    tools = {tool.name: tool.annotations for tool in asyncio.run(server.list_tools())}
    annotations = tools["system_volume_get"]
    assert annotations is not None and annotations.read_only_hint is True


def test_volume_set_puts_the_volume_with_the_gate_on_and_sends_nothing_with_it_off(
    stub: StubEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] system_volume_set(20) is called with the destructive gate on [then] the stub receives one PUT with {"volume": 20}, and with the gate off the tool raises destructive_blocked and sends nothing, [else stop]."""
    monkeypatch.delenv(ENABLE_DESTRUCTIVE_ENV, raising=False)
    server = _server(stub.lock)
    assert "destructive_blocked" in _error_text(server, "system_volume_set", {"volume": 20})
    assert stub.calls == []

    monkeypatch.setenv(ENABLE_DESTRUCTIVE_ENV, "1")
    stub.answer = {"volume": 20, "muted": False, "backend": "osascript"}
    result = _call(server, "system_volume_set", {"volume": 20})
    assert result.is_error is False
    assert result.structured_content == stub.answer
    assert stub.calls == [("PUT", "/api/v1/system/audio/volume", {"volume": 20})]
    tools = {tool.name: tool.annotations for tool in asyncio.run(server.list_tools())}
    annotations = tools["system_volume_set"]
    assert annotations is not None and annotations.destructive_hint is True


def test_a_503_or_a_missing_engine_is_a_tool_error_never_an_empty_success(
    stub: StubEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the stub answers 503 {detail: {code, reason}} or no engine lock resolves [then] the tool raises the shared tool error carrying that code, or engine_not_running, never an empty success, [else stop]."""
    monkeypatch.setenv(ENABLE_DESTRUCTIVE_ENV, "1")
    stub.status = 503
    stub.answer = {"detail": {"code": "volume_unavailable", "reason": "no osascript on this host"}}
    server = _server(stub.lock)
    for tool, arguments in (("system_volume_get", {}), ("system_volume_set", {"volume": 20})):
        document = _error_document(server, tool, arguments)
        assert document["error"] == "volume_unavailable"
        assert document["status_code"] == 503

    missing = _server(tmp_path / "no-such.lock")
    for tool, arguments in (("system_volume_get", {}), ("system_volume_set", {"volume": 20})):
        assert _error_document(missing, tool, arguments)["error"] == "engine_not_running"
