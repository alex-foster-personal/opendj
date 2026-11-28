"""MCP order_timings: command round trips for agents (issue #15326).

[if] an agent calls order_timings [then] the engine receives one GET /api/v1/commands/timings and the tool returns its body unchanged, [else stop].
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from apps.opendj_cli.mcp_perf_readout_tools import register_perf_readout_tools
from apps.opendj_cli.mcp_sdk import CallToolResult, MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error

pytestmark = pytest.mark.requirement("AGENT-15662")

TIMINGS = {
    "count": 3,
    "max_orders": 200,
    "total_ms": {"p50": 41.0, "p95": 88.5},
    "claim_ms": {"p50": 12.0, "p95": 30.0},
    "execute_ms": {"p50": 29.0, "p95": 58.5},
    "by_type": {"deck.play": {"count": 3, "total_ms": {"p50": 41.0, "p95": 88.5}}},
}
EMPTY = {
    "count": 0,
    "max_orders": 200,
    "total_ms": {"p50": None, "p95": None},
    "claim_ms": {"p50": None, "p95": None},
    "execute_ms": {"p50": None, "p95": None},
    "by_type": {},
}


@dataclass
class StubEngine:
    lock: Path
    calls: list[tuple[str, str]] = field(default_factory=list)
    answer: dict[str, Any] = field(default_factory=lambda: TIMINGS)


@pytest.fixture
def stub(tmp_path: Path) -> Iterator[StubEngine]:
    engine = StubEngine(lock=tmp_path / ".engine.lock")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            engine.calls.append((self.command, self.path))
            payload = json.dumps(engine.answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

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
    server = MCPServer("order-timings-test")
    register_perf_readout_tools(
        server, lock_path=lambda: lock, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    return server


def _refusal(error: ToolError) -> dict[str, Any]:
    return json.loads(str(error).removeprefix("Error executing tool order_timings: "))


def test_order_timings_gets_the_route_once_and_is_read_only(stub: StubEngine) -> None:
    """[if] order_timings() is called [then] the engine receives exactly one GET /api/v1/commands/timings and the tool returns the body unchanged, annotated read-only, [else stop]."""
    server = _server(stub.lock)
    result = asyncio.run(server.call_tool("order_timings", {}))
    assert stub.calls == [("GET", "/api/v1/commands/timings")]
    assert isinstance(result, CallToolResult) and result.structured_content == TIMINGS
    tools = {tool.name: tool.annotations for tool in asyncio.run(server.list_tools())}
    annotations = tools["order_timings"]
    assert annotations is not None and annotations.read_only_hint is True


def test_no_orders_yet_is_returned_as_is(stub: StubEngine) -> None:
    """[if] the engine answers count 0 [then] the tool returns that body as is and never invents a p50 or p95, [else stop]."""
    stub.answer = EMPTY
    result = asyncio.run(_server(stub.lock).call_tool("order_timings", {}))
    assert isinstance(result, CallToolResult) and result.structured_content == EMPTY


def test_a_dead_engine_or_no_lock_is_a_tool_error(tmp_path: Path) -> None:
    """[if] the engine is unreachable or no lock resolves [then] the tool raises engine_unreachable or engine_not_running, as perf_readouts does, [else stop]."""
    with pytest.raises(ToolError) as missing:
        asyncio.run(_server(tmp_path / "missing.lock").call_tool("order_timings", {}))
    assert _refusal(missing.value)["error"] == "engine_not_running"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    lock = tmp_path / "dead.lock"
    lock.write_text(json.dumps({"host": "127.0.0.1", "port": port}), encoding="utf-8")
    with pytest.raises(ToolError) as dead:
        asyncio.run(_server(lock).call_tool("order_timings", {}))
    assert _refusal(dead.value)["error"] == "engine_unreachable"
