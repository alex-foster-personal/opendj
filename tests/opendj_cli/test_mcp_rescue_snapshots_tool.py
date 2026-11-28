"""MCP ``rescue_snapshots``: a read-only twin of ``GET /api/v1/rescue/snapshots``.

The tools are registered on a real MCP server and called the way the SDK
calls them. A stub engine on a real socket records each request and answers
with the route's documented body or a refusal.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apps.opendj_cli import mcp_session_tools
from apps.opendj_cli.mcp_sdk import MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error
from apps.opendj_cli.origin import EngineNotRunning

SNAPSHOTS = {
    "snapshots": [
        {"snapshot_id": "r-1", "taken_at_ms": 1763330000000, "age_ms": 42000, "deck_count": 2},
    ]
}


@dataclass
class StubEngine:
    status: int = 200
    body: Any = field(default_factory=lambda: SNAPSHOTS)
    requests: list[tuple[str, str]] = field(default_factory=list)


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubEngine]:
    stub = StubEngine()

    class Answer(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            stub.requests.append((self.command, self.path))
            payload = json.dumps(stub.body).encode()
            self.send_response(stub.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = _answer
        do_POST = _answer

        def log_message(self, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(mcp_session_tools, "resolve_origin", lambda lock_path: SimpleNamespace(base_url=base_url))
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def _server() -> MCPServer:
    server = MCPServer("rescue-snapshots-test")
    mcp_session_tools.register_session_tools(
        server, lock_path=lambda: None, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    return server


def _structured(result: Any) -> Any:
    """The tool's return value, whichever shape this SDK's ``call_tool`` hands back."""
    if isinstance(result, tuple):
        return result[1].get("result", result[1])
    return getattr(result, "structured_content", result)


@pytest.mark.requirement("AGENT-15724")
def test_rescue_snapshots_reads_the_ring_once_and_is_read_only(engine: StubEngine) -> None:
    """[if] rescue_snapshots() is called [then] the engine gets exactly one GET rescue/snapshots and the tool returns the body unchanged, annotated read-only, [else stop]."""
    server = _server()
    result = asyncio.run(server.call_tool("rescue_snapshots", {}))

    assert engine.requests == [("GET", "/api/v1/rescue/snapshots")]
    assert _structured(result) == SNAPSHOTS
    annotations = {tool.name: tool.annotations for tool in asyncio.run(server.list_tools())}
    assert annotations["rescue_snapshots"].read_only_hint is True


@pytest.mark.requirement("AGENT-15724")
def test_an_empty_ring_is_an_empty_list_not_an_error(engine: StubEngine) -> None:
    """[if] the engine answers {"snapshots": []} [then] the tool returns that empty list, never an error, [else stop]."""
    engine.body = {"snapshots": []}

    result = asyncio.run(_server().call_tool("rescue_snapshots", {}))

    assert _structured(result) == {"snapshots": []}


@pytest.mark.requirement("AGENT-15724")
def test_a_refusal_or_no_engine_is_a_tool_error_and_nothing_is_restored(
    engine: StubEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the engine answers 503 or no lock resolves [then] the tool raises a tool error with the status or the engine-not-running error, and never POSTs a restore, [else stop]."""
    engine.status = 503
    engine.body = {"detail": "engine config unavailable"}
    with pytest.raises(ToolError) as refused:
        asyncio.run(_server().call_tool("rescue_snapshots", {}))
    assert '"status_code": 503' in str(refused.value)

    def no_engine(lock_path: object) -> None:
        raise EngineNotRunning("the engine is not running", Path("/nonexistent/.engine.lock"))

    monkeypatch.setattr(mcp_session_tools, "resolve_origin", no_engine)
    with pytest.raises(ToolError) as down:
        asyncio.run(_server().call_tool("rescue_snapshots", {}))
    assert "engine_not_running" in str(down.value)
    assert all(method == "GET" for method, _ in engine.requests)
    assert ("POST", "/api/v1/rescue/restore") not in engine.requests
