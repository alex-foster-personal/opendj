"""MCP ``rekordbox_writeback_gate``: a read-only twin of ``GET /api/v1/rekordbox/writeback-gate``.

The tools are registered on a real MCP server and called the way the SDK
calls them. A stub engine on a real socket records each request and answers
with the route's documented body.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any

import pytest

from apps.opendj_cli import mcp_rekordbox_analyse_tools
from apps.opendj_cli.mcp_safety import ENABLE_DESTRUCTIVE_ENV
from apps.opendj_cli.mcp_sdk import MCPServer
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error

GATE = {
    "enabled": False,
    "code": "REKORDBOX_WRITEBACK_DISABLED",
    "message": "Writing to Rekordbox is off.",
    "ui_title": "Rekordbox writes are off",
    "env_var": "OPENDJ_REKORDBOX_WRITEBACK",
    "surfaces": [{"surface_id": "analyse-apply", "kind": "db", "entrypoint": "apply", "target": "master.db"}],
}


@dataclass
class StubEngine:
    body: Any = field(default_factory=lambda: GATE)
    requests: list[tuple[str, str]] = field(default_factory=list)


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubEngine]:
    stub = StubEngine()

    class Answer(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            stub.requests.append((self.command, self.path))
            payload = json.dumps(stub.body).encode()
            self.send_response(200)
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
    monkeypatch.setattr(
        mcp_rekordbox_analyse_tools, "resolve_origin", lambda lock_path: SimpleNamespace(base_url=base_url)
    )
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def _server() -> MCPServer:
    server = MCPServer("writeback-gate-test")
    mcp_rekordbox_analyse_tools.register_rekordbox_analyse_tools(
        server, lock_path=lambda: None, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    return server


def _structured(result: Any) -> Any:
    """The tool's return value, whichever shape this SDK's ``call_tool`` hands back."""
    if isinstance(result, tuple):
        return result[1].get("result", result[1])
    return getattr(result, "structured_content", result)


@pytest.mark.requirement("AGENT-15685")
def test_the_gate_tool_reads_the_route_once_and_is_read_only(engine: StubEngine) -> None:
    """[if] rekordbox_writeback_gate() is called [then] the engine gets exactly one GET writeback-gate and the tool returns the body unchanged, annotated read-only, [else stop]."""
    server = _server()
    result = asyncio.run(server.call_tool("rekordbox_writeback_gate", {}))

    assert engine.requests == [("GET", "/api/v1/rekordbox/writeback-gate")]
    assert _structured(result) == GATE
    annotations = {tool.name: tool.annotations for tool in asyncio.run(server.list_tools())}
    assert annotations["rekordbox_writeback_gate"].read_only_hint is True


@pytest.mark.requirement("AGENT-15685")
def test_the_gate_tool_answers_with_the_destructive_gate_closed(
    engine: StubEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] OPENDJ_MCP_ENABLE_DESTRUCTIVE is unset [then] the gate tool still answers, since it is a read, [else stop]."""
    monkeypatch.delenv(ENABLE_DESTRUCTIVE_ENV, raising=False)

    result = asyncio.run(_server().call_tool("rekordbox_writeback_gate", {}))

    assert _structured(result) == GATE


@pytest.mark.requirement("AGENT-15685")
def test_the_analyse_tools_still_reach_the_analyse_routes(engine: StubEngine, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the three analyse tools are called [then] they reach /api/v1/rekordbox/analyse plan, apply and adopt as before, [else stop]."""
    monkeypatch.setenv(ENABLE_DESTRUCTIVE_ENV, "1")
    engine.body = {"ok": True}
    server = _server()

    asyncio.run(server.call_tool("rekordbox_analyse_plan", {}))
    asyncio.run(server.call_tool("rekordbox_analyse_apply", {"plan_sha": "abc", "cloud_sync_off_confirmed": True}))
    asyncio.run(server.call_tool("rekordbox_analyse_adopt", {}))

    assert engine.requests == [
        ("GET", "/api/v1/rekordbox/analyse/plan"),
        ("POST", "/api/v1/rekordbox/analyse/apply"),
        ("POST", "/api/v1/rekordbox/analyse/adopt"),
    ]
