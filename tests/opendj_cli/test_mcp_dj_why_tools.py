"""MCP ``why_this_track`` and ``transition_verdict``: twins of ``opendj dj why`` and ``opendj dj verdict``.

The tools are registered on a real MCP server and called the way the SDK
calls them. A stub engine on a real socket records each request and answers
with the decision-record route's documented shapes and refusals.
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

from apps.opendj_cli import mcp_dj_tools
from apps.opendj_cli.mcp_sdk import MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_identity_mismatch, _engine_not_running, _tool_error

RECORD = {
    "out_track_id": "sidA",
    "in_track_id": "sidB",
    "decided_at": "2026-11-16T21:00:00Z",
    "decision": {"reason": "closest key", "shortlist": ["sidB"], "chosen": "c1", "candidates": []},
    "played": None,
    "verdict": None,
    "verdict_at": None,
}


@dataclass
class StubEngine:
    status: int = 200
    body: Any = field(default_factory=lambda: RECORD)
    requests: list[tuple[str, str, Any]] = field(default_factory=list)


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubEngine]:
    stub = StubEngine()

    class Answer(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            sent = json.loads(self.rfile.read(length)) if length else None
            stub.requests.append((self.command, self.path, sent))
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
    monkeypatch.setattr(mcp_dj_tools, "resolve_verified_origin", lambda lock_path: SimpleNamespace(base_url=base_url))
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def _server() -> MCPServer:
    server = MCPServer("dj-why-test")
    mcp_dj_tools.register_dj_tools(
        server,
        lock_path=lambda: None,
        tool_error=_tool_error,
        engine_not_running=_engine_not_running,
        engine_identity_mismatch=_engine_identity_mismatch,
    )
    return server


def _structured(result: Any) -> Any:
    """The tool's return value, whichever shape this SDK's ``call_tool`` hands back."""
    if isinstance(result, tuple):
        return result[1].get("result", result[1])
    return getattr(result, "structured_content", result)


@pytest.mark.requirement("AGENT-15531")
def test_why_this_track_reads_the_pair_record_unchanged_and_read_only(engine: StubEngine) -> None:
    """[if] why_this_track(pair="sidA:sidB") is called [then] the engine gets exactly GET transitions/last?pair=sidA%3AsidB and the tool returns the body unchanged, read-only, [else stop]."""
    server = _server()
    result = asyncio.run(server.call_tool("why_this_track", {"pair": "sidA:sidB"}))

    assert engine.requests == [("GET", "/api/v1/dj/transitions/last?pair=sidA%3AsidB", None)]
    assert _structured(result) == RECORD
    annotations = {tool.name: tool.annotations for tool in asyncio.run(server.list_tools())}
    assert annotations["why_this_track"].read_only_hint is True


@pytest.mark.requirement("AGENT-15531")
def test_transition_verdict_posts_one_verdict(engine: StubEngine) -> None:
    """[if] transition_verdict("good", "sidA", "sidB") is called [then] the engine gets one POST transitions/verdict with out, in and verdict and nothing else, [else stop]."""
    engine.body = {**RECORD, "verdict": "good", "verdict_at": "2026-11-16T21:05:00Z"}

    asyncio.run(_server().call_tool("transition_verdict", {"verdict": "good", "out_id": "sidA", "in_id": "sidB"}))

    assert engine.requests == [
        ("POST", "/api/v1/dj/transitions/verdict", {"out": "sidA", "in": "sidB", "verdict": "good"})
    ]


@pytest.mark.requirement("AGENT-15531")
def test_a_missing_decision_is_a_tool_error_with_its_code(engine: StubEngine) -> None:
    """[if] the engine answers 404 decision_not_found [then] the tool raises a tool error carrying that code, never an empty success, [else stop]."""
    engine.status = 404
    engine.body = {"error": "decision_not_found", "message": "no AutoPlay decision stored for sidA:sidB"}

    with pytest.raises(ToolError) as raised:
        asyncio.run(_server().call_tool("why_this_track", {"pair": "sidA:sidB"}))

    assert "decision_not_found" in str(raised.value)
