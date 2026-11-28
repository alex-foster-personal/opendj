"""MCP voice_probe: an agent tests what a typed voice command would do (issue #15667).

[if] an agent calls voice_probe(text) [then] the engine receives one POST /api/v1/voice/probe with {text} and the grammar's verdict comes back unchanged, [else stop].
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
from apps.opendj_cli.mcp_voice_tools import register_voice_tools

pytestmark = pytest.mark.requirement("AGENT-16061")

NEXT_TRACK = {
    "transcript": "next track",
    "intent": "NEXT_TRACK",
    "slots": {},
    "blocked": False,
    "reason": None,
    "reply": "Loading the next track",
    "client_action": None,
    "probe_only": True,
}


@dataclass
class StubEngine:
    lock: Path
    calls: list[tuple[str, str, Any]] = field(default_factory=list)
    status: int = 200
    answer: dict[str, Any] = field(default_factory=lambda: dict(NEXT_TRACK))


@pytest.fixture
def stub(tmp_path: Path) -> Iterator[StubEngine]:
    engine = StubEngine(lock=tmp_path / ".engine.lock")

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            engine.calls.append((self.command, self.path, json.loads(self.rfile.read(length)) if length else None))
            payload = json.dumps(engine.answer).encode()
            self.send_response(engine.status)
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
    server = MCPServer("voice-probe-test")
    register_voice_tools(server, lock_path=lambda: lock, tool_error=_tool_error, engine_not_running=_engine_not_running)
    return server


def _probe(server: MCPServer, text: str) -> dict[str, Any] | None:
    result = asyncio.run(server.call_tool("voice_probe", {"text": text}))
    assert isinstance(result, CallToolResult)
    assert result.is_error is False
    return result.structured_content


def _refusal(server: MCPServer, text: str) -> dict[str, Any]:
    with pytest.raises(ToolError) as caught:
        asyncio.run(server.call_tool("voice_probe", {"text": text}))
    message = str(caught.value)
    return json.loads(message[message.index("{") :])


def test_probe_posts_the_text_once_and_returns_the_body(stub: StubEngine) -> None:
    """[if] voice_probe("next track") is called against a stub engine [then] the stub receives exactly one POST /api/v1/voice/probe with {"text": "next track"} and the tool returns the body unchanged, [else stop]."""
    assert _probe(_server(stub.lock), "next track") == NEXT_TRACK
    assert stub.calls == [("POST", "/api/v1/voice/probe", {"text": "next track"})]


@pytest.mark.parametrize(
    "answer",
    [
        {**NEXT_TRACK, "transcript": "save cue", "intent": "SAVE_CUE", "blocked": True, "reason": "destructive"},
        {**NEXT_TRACK, "transcript": "make it pop", "intent": None, "reason": "grammar_miss", "reply": None},
    ],
)
def test_a_blocked_intent_or_a_grammar_miss_is_returned_not_raised(stub: StubEngine, answer: dict[str, Any]) -> None:
    """[if] the stub answers a blocked SAVE_CUE or an intent null with reason grammar_miss [then] the tool returns that body unchanged, not an error, [else stop]."""
    stub.answer = answer
    assert _probe(_server(stub.lock), answer["transcript"]) == answer


def test_unavailable_or_no_engine_is_a_tool_error_and_the_server_lists_the_tool(
    stub: StubEngine, tmp_path: Path
) -> None:
    """[if] the stub answers 503 voice_probe_unavailable or no engine lock resolves [then] the tool raises the shared tool error with that code or engine_not_running, and the server's tool list includes voice_probe, [else stop]."""
    stub.status = 503
    stub.answer = {"detail": {"code": "voice_probe_unavailable", "message": "apps.voice unavailable"}}
    document = _refusal(_server(stub.lock), "next track")
    assert document["error"] == "voice_probe_unavailable"
    assert document["status_code"] == 503

    assert _refusal(_server(tmp_path / "no-such.lock"), "next track")["error"] == "engine_not_running"

    names = {tool.name for tool in asyncio.run(create_server().list_tools())}
    assert "voice_probe" in names
