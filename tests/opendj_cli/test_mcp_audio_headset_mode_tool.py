"""MCP audio_headset_mode: the headset-mode banner's verdict for agents (issue #15287).

[if] an agent calls audio_headset_mode [then] the engine receives one GET /api/v1/audio-headset-mode and the tool returns its body unchanged, [else stop].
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
from apps.opendj_cli.mcp_sdk import CallToolResult, MCPServer
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error

pytestmark = pytest.mark.requirement("BTHFP-15479")

HEADSET_MODE = {
    "supported": True,
    "verdict": "headset_mode",
    "output": {"name": "AirPods", "transport": "bluetooth", "nominal_sample_rate": 16000.0},
    "input": {"name": "AirPods", "transport": "bluetooth", "nominal_sample_rate": 16000.0},
    "error": None,
}


@dataclass
class StubEngine:
    lock: Path
    calls: list[tuple[str, str]] = field(default_factory=list)
    answer: dict[str, Any] = field(default_factory=lambda: dict(HEADSET_MODE))


@pytest.fixture
def stub(tmp_path: Path) -> Iterator[StubEngine]:
    engine = StubEngine(lock=tmp_path / ".engine.lock")

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            engine.calls.append((self.command, self.path))
            payload = json.dumps(engine.answer).encode()
            self.send_response(200)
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
    server = MCPServer("audio-headset-test")
    register_audio_tools(server, lock_path=lambda: lock, tool_error=_tool_error, engine_not_running=_engine_not_running)
    return server


def _call(server: MCPServer, tool: str) -> dict[str, Any] | None:
    result = asyncio.run(server.call_tool(tool, {}))
    assert isinstance(result, CallToolResult)
    return result.structured_content


def test_headset_mode_gets_the_route_once_and_returns_the_body_read_only(stub: StubEngine) -> None:
    """[if] audio_headset_mode() is called [then] the engine receives exactly one GET /api/v1/audio-headset-mode and the tool returns the body unchanged, annotated read-only, [else stop]."""
    server = _server(stub.lock)
    assert _call(server, "audio_headset_mode") == HEADSET_MODE
    assert stub.calls == [("GET", "/api/v1/audio-headset-mode")]
    tools = {tool.name: tool.annotations for tool in asyncio.run(server.list_tools())}
    annotations = tools["audio_headset_mode"]
    assert annotations is not None and annotations.read_only_hint is True


def test_unsupported_is_passed_through_never_clear(stub: StubEngine) -> None:
    """[if] the engine answers supported false with verdict unsupported [then] the tool returns supported false as is, never a clear verdict, [else stop]."""
    stub.answer = {"supported": False, "verdict": "unsupported", "output": None, "input": None, "error": "not macOS"}
    document = _call(_server(stub.lock), "audio_headset_mode")
    assert document == stub.answer
    assert document is not None and document["verdict"] != "clear"


def test_the_three_existing_audio_tools_hit_their_routes_as_before(
    stub: StubEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the three existing audio tools are called [then] they still hit output-health, input-devices and reconnect-speaker under /api/v1/audio, [else stop]."""
    monkeypatch.setenv(ENABLE_DESTRUCTIVE_ENV, "1")
    server = _server(stub.lock)
    for tool in ("audio_output_health", "audio_input_devices", "audio_reconnect_speaker"):
        _call(server, tool)
    assert stub.calls == [
        ("GET", "/api/v1/audio/output-health"),
        ("GET", "/api/v1/audio/input-devices"),
        ("POST", "/api/v1/audio/reconnect-speaker"),
    ]
