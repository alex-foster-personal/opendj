"""MCP ``preflight``: a read-only twin of the boot gate, ``GET /api/v1/preflight`` (issue #15876).

[if] an agent calls preflight() [then] the engine receives one GET /api/v1/preflight and the tool returns the gate unchanged, [else stop].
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

pytestmark = pytest.mark.requirement("PREFLIGHT-16082")

FAILING = {
    "status": "fail",
    "advisories": 0,
    "checks": [
        {
            "id": "audio-access",
            "label": "Audio files readable",
            "status": "fail",
            "detail": "0 of 5 sampled tracks readable",
            "remediation": "Reconnect the drive that holds your music, then re-check.",
            "severity": "blocking",
        }
    ],
}


@dataclass
class StubEngine:
    status: int = 200
    body: Any = field(default_factory=lambda: FAILING)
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
    server = MCPServer("preflight-test")
    mcp_session_tools.register_session_tools(
        server, lock_path=lambda: None, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    return server


def _structured(result: Any) -> Any:
    """The tool's return value, whichever shape this SDK's ``call_tool`` hands back."""
    if isinstance(result, tuple):
        return result[1].get("result", result[1])
    return getattr(result, "structured_content", result)


def test_a_failed_gate_is_returned_unchanged_from_one_get_and_is_read_only(engine: StubEngine) -> None:
    """[if] preflight() is called and the engine answers status fail with a blocking row [then] one GET, the body unchanged as a result, annotated read-only, [else stop]."""
    server = _server()
    result = asyncio.run(server.call_tool("preflight", {}))

    assert engine.requests == [("GET", "/api/v1/preflight")]
    assert _structured(result) == FAILING
    annotations = {tool.name: tool.annotations for tool in asyncio.run(server.list_tools())}
    assert annotations["preflight"].read_only_hint is True


@pytest.mark.parametrize("status", [404, 503])
def test_a_non_2xx_or_no_engine_is_a_tool_error(
    engine: StubEngine, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    """[if] the engine answers a non-2xx or no lock resolves [then] the tool raises the shared tool error with the status code or engine-not-running, never an empty success, [else stop]."""
    engine.status = status
    engine.body = {"detail": "gate unavailable"}
    with pytest.raises(ToolError) as refused:
        asyncio.run(_server().call_tool("preflight", {}))
    assert f'"status_code": {status}' in str(refused.value)

    def no_engine(lock_path: object) -> None:
        raise EngineNotRunning("the engine is not running", Path("/nonexistent/.engine.lock"))

    monkeypatch.setattr(mcp_session_tools, "resolve_origin", no_engine)
    with pytest.raises(ToolError) as down:
        asyncio.run(_server().call_tool("preflight", {}))
    assert "engine_not_running" in str(down.value)
