"""MCP stem_state and stem_cache_status: read-only stem reads for agents (issue #15294).

[if] an agent calls stem_state or stem_cache_status [then] the engine receives one GET and the tool returns its body unchanged, [else stop].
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

from apps.opendj_cli.mcp_sdk import CallToolResult, MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error, create_server
from apps.opendj_cli.mcp_stems_tools import register_stems_tools

pytestmark = pytest.mark.requirement("STEM-15489")

STATE = {"stable_id": "abc123", "state": "cloud", "parts": ["vocals", "drums", "bass", "other"]}
LOW_DISK = {"state": "low_disk", "free_bytes": 1024, "floor_bytes": 4096, "cache_bytes": 9000}


@dataclass
class StubEngine:
    lock: Path
    calls: list[tuple[str, str]] = field(default_factory=list)
    answer: tuple[int, Any] = (200, STATE)


@pytest.fixture
def stub(tmp_path: Path) -> Iterator[StubEngine]:
    engine = StubEngine(lock=tmp_path / ".engine.lock")

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            engine.calls.append((self.command, self.path))
            status, body = engine.answer
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_PUT = _answer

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
    server = MCPServer("stems-test")
    register_stems_tools(server, lock_path=lambda: lock, tool_error=_tool_error, engine_not_running=_engine_not_running)
    return server


def _refusal(error: ToolError, tool: str) -> dict[str, Any]:
    return json.loads(str(error).removeprefix(f"Error executing tool {tool}: "))


def test_stem_state_gets_the_route_once_and_both_tools_are_read_only(stub: StubEngine) -> None:
    """[if] stem_state("abc123") is called [then] the engine receives exactly one GET stems/state, the tool returns the body unchanged, and both tools are read-only, [else stop]."""
    result = asyncio.run(_server(stub.lock).call_tool("stem_state", {"stable_id": "abc123"}))
    assert stub.calls == [("GET", "/api/v1/tracks/abc123/stems/state")]
    assert isinstance(result, CallToolResult) and result.structured_content == STATE
    tools = {tool.name: tool.annotations for tool in asyncio.run(create_server().list_tools())}
    for name in ("stem_state", "stem_cache_status"):
        annotations = tools[name]
        assert annotations is not None and annotations.read_only_hint is True


def test_stem_cache_status_returns_low_disk_unchanged_and_writes_nothing(stub: StubEngine) -> None:
    """[if] stem_cache_status() is called and the engine answers low_disk [then] the tool returns that body unchanged and sends no POST or PUT, [else stop]."""
    stub.answer = (200, LOW_DISK)
    result = asyncio.run(_server(stub.lock).call_tool("stem_cache_status", {}))
    assert isinstance(result, CallToolResult) and result.structured_content == LOW_DISK
    assert stub.calls == [("GET", "/api/v1/stems/cache/status")]


def test_a_404_is_a_tool_error(stub: StubEngine) -> None:
    """[if] the route answers 404 [then] stem_state raises the shared tool error, never an empty success, [else stop]."""
    stub.answer = (404, {"detail": "unknown track"})
    with pytest.raises(ToolError) as refused:
        asyncio.run(_server(stub.lock).call_tool("stem_state", {"stable_id": "nope"}))
    document = _refusal(refused.value, "stem_state")
    assert document["status_code"] == 404
    assert "unknown track" in document["body"]


@pytest.mark.parametrize(("tool", "arguments"), [("stem_state", {"stable_id": "abc123"}), ("stem_cache_status", {})])
def test_no_engine_lock_is_engine_not_running(tmp_path: Path, tool: str, arguments: dict[str, Any]) -> None:
    """[if] no engine lock resolves [then] the tool raises the engine-not-running error, never an empty success, [else stop]."""
    with pytest.raises(ToolError) as refused:
        asyncio.run(_server(tmp_path / "missing.lock").call_tool(tool, arguments))
    assert _refusal(refused.value, tool)["error"] == "engine_not_running"
