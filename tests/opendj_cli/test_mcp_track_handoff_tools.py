"""MCP track_open_in and track_handoff_apps against a stub engine (issue #15275).

[if] an agent calls track_handoff_apps or track_open_in [then] the engine receives the hand-off route call and a 422 refusal is a tool error with its code, [else stop].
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
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error
from apps.opendj_cli.mcp_track_tools import register_track_tools

pytestmark = pytest.mark.requirement("HANDOFF-15474")

APPS = [
    {"app": "rekordbox", "label": "rekordbox", "available": True, "reason": None},
    {"app": "djay", "label": "djay Pro", "available": False, "reason": "djay Pro is not installed"},
]


@dataclass
class StubEngine:
    lock: Path
    calls: list[tuple[str, str]] = field(default_factory=list)
    answer: tuple[int, Any] = (204, None)


@pytest.fixture
def stub(tmp_path: Path) -> Iterator[StubEngine]:
    engine = StubEngine(lock=tmp_path / ".engine.lock")

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            engine.calls.append((self.command, self.path))
            status, body = engine.answer
            self.send_response(status)
            if body is None:
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            payload = json.dumps(body).encode()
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
    server = MCPServer("track-handoff-test")
    register_track_tools(server, lock_path=lambda: lock, tool_error=_tool_error, engine_not_running=_engine_not_running)
    return server


def test_open_in_posts_the_app_and_returns_opened(stub: StubEngine) -> None:
    """[if] track_open_in("abc123", "rekordbox") is called against an engine answering 204 [then] it posts open-in with app rekordbox and returns opened true, [else stop]."""
    result = asyncio.run(_server(stub.lock).call_tool("track_open_in", {"stable_id": "abc123", "app": "rekordbox"}))
    assert stub.calls == [("POST", "/api/v1/tracks/abc123:open-in?app=rekordbox")]
    assert isinstance(result, CallToolResult)
    assert result.structured_content == {"opened": True, "app": "rekordbox", "stable_id": "abc123"}


def test_a_422_refusal_is_a_tool_error_with_its_code_and_message(stub: StubEngine) -> None:
    """[if] the engine answers 422 with a detail.code [then] track_open_in raises a tool error carrying that code and message, [else stop]."""
    stub.answer = (422, {"detail": {"code": "HANDOFF_APP_MISSING", "message": "djay Pro is not installed"}})
    with pytest.raises(ToolError) as refused:
        asyncio.run(_server(stub.lock).call_tool("track_open_in", {"stable_id": "abc123", "app": "djay"}))
    document = json.loads(str(refused.value).removeprefix("Error executing tool track_open_in: "))
    assert document["status_code"] == 422
    assert document["code"] == "HANDOFF_APP_MISSING"
    assert document["message"] == "djay Pro is not installed"


def test_handoff_apps_returns_the_route_list_unchanged_and_is_read_only(stub: StubEngine) -> None:
    """[if] track_handoff_apps() is called [then] it returns the route's apps list unchanged and is annotated read-only, [else stop]."""
    stub.answer = (200, {"apps": APPS})
    server = _server(stub.lock)
    result = asyncio.run(server.call_tool("track_handoff_apps", {}))
    assert stub.calls == [("GET", "/api/v1/handoff/apps")]
    assert isinstance(result, CallToolResult)
    assert result.structured_content == {"apps": APPS}
    tools = {tool.name: tool.annotations for tool in asyncio.run(server.list_tools())}
    annotations = tools["track_handoff_apps"]
    assert annotations is not None and annotations.read_only_hint is True
