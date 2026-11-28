"""MCP energy_peak_pressure: the peak energy pressure coach for agents (issue #15332).

[if] an agent calls energy_peak_pressure [then] the engine receives one POST /api/v1/copilot/peak-pressure and the tool returns its body unchanged, [else stop].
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

from apps.opendj_cli.mcp_energy_tools import register_energy_tools
from apps.opendj_cli.mcp_sdk import CallToolResult, MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error

pytestmark = pytest.mark.requirement("AI-15735")

PRESSURE = {
    "score": 0.36,
    "cue": "keep_building",
    "scored_tracks": 2,
    "skipped_unknown": 0,
    "cue_label": "keep building",
    "advisory": "Educational coach from track metadata, not the room.",
    "limitation": "Metadata energy is not crowd response.",
}


@dataclass
class StubEngine:
    lock: Path
    calls: list[tuple[str, str, Any]] = field(default_factory=list)
    answer: tuple[int, Any] = (200, PRESSURE)


@pytest.fixture
def stub(tmp_path: Path) -> Iterator[StubEngine]:
    engine = StubEngine(lock=tmp_path / ".engine.lock")

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            engine.calls.append((self.command, self.path, json.loads(raw) if raw else None))
            status, body = engine.answer
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = _answer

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
    server = MCPServer("energy-peak-pressure-test")
    register_energy_tools(
        server, lock_path=lambda: lock, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    return server


def test_peak_pressure_posts_the_session_ids_and_is_read_only(stub: StubEngine) -> None:
    """[if] energy_peak_pressure(["sidA", "sidB"]) is called [then] the engine receives exactly one POST /api/v1/copilot/peak-pressure with those session_ids and the tool returns the body unchanged, annotated read-only, [else stop]."""
    server = _server(stub.lock)
    result = asyncio.run(server.call_tool("energy_peak_pressure", {"session_ids": ["sidA", "sidB"]}))
    assert stub.calls == [("POST", "/api/v1/copilot/peak-pressure", {"session_ids": ["sidA", "sidB"]})]
    assert isinstance(result, CallToolResult) and result.structured_content == PRESSURE
    tools = {tool.name: tool.annotations for tool in asyncio.run(server.list_tools())}
    annotations = tools["energy_peak_pressure"]
    assert annotations is not None and annotations.read_only_hint is True


def test_an_unknown_id_is_a_tool_error_with_its_code_and_message(stub: StubEngine) -> None:
    """[if] the engine answers 404 not_found for an unknown id [then] the tool raises a tool error carrying that code and message, [else stop]."""
    stub.answer = (404, {"error": "not_found", "message": "unknown stable_id: 'nope'"})
    with pytest.raises(ToolError) as refused:
        asyncio.run(_server(stub.lock).call_tool("energy_peak_pressure", {"session_ids": ["nope"]}))
    document = json.loads(str(refused.value).removeprefix("Error executing tool energy_peak_pressure: "))
    assert document["status_code"] == 404
    assert document["detail"] == {"error": "not_found", "message": "unknown stable_id: 'nope'"}


def test_the_existing_energy_tools_still_reach_the_energy_routes(stub: StubEngine) -> None:
    """[if] the existing energy tools are called [then] they still reach /api/v1/energy exactly as before, [else stop]."""
    stub.answer = (200, {"ok": True})
    server = _server(stub.lock)
    asyncio.run(server.call_tool("energy_status", {}))
    asyncio.run(server.call_tool("energy_backfill_plan", {}))
    asyncio.run(server.call_tool("energy_backfill_stage", {}))
    assert [(method, path) for method, path, _body in stub.calls] == [
        ("GET", "/api/v1/energy/status?share_across_duplicates=false"),
        ("POST", "/api/v1/energy/backfill/plan"),
        ("POST", "/api/v1/energy/backfill/stage"),
    ]
