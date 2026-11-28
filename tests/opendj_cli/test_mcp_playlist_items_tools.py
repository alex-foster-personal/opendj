"""MCP playlist_add_tracks and playlist_remove_tracks against a stub engine (issue #15268).

[if] an agent calls playlist_add_tracks or playlist_remove_tracks [then] the engine receives one items:add or items:remove call and a refusal is a tool error, [else stop].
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

from apps.opendj_cli.mcp_playlist_tools import register_playlist_tools
from apps.opendj_cli.mcp_sdk import CallToolResult, MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error

pytestmark = pytest.mark.requirement("LIBUX-15471")

ADDED = {"playlist_id": "42", "name": "Set", "added": [{"item_id": "9", "stable_id": "sidA", "position": 3}]}


@dataclass
class StubEngine:
    lock: Path
    calls: list[tuple[str, str, Any]] = field(default_factory=list)
    answer: tuple[int, Any] = (200, ADDED)


@pytest.fixture
def stub(tmp_path: Path) -> Iterator[StubEngine]:
    engine = StubEngine(lock=tmp_path / ".engine.lock")

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            engine.calls.append((self.command, self.path, json.loads(raw) if raw else None))
            status, body = engine.answer
            payload = json.dumps(body).encode()
            self.send_response(status)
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
    server = MCPServer("playlist-items-test")
    register_playlist_tools(
        server, lock_path=lambda: lock, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    return server


def _refusal(error: ToolError, tool: str) -> dict[str, Any]:
    return json.loads(str(error).removeprefix(f"Error executing tool {tool}: "))


def test_add_tracks_posts_stable_ids_and_position_and_returns_the_body(stub: StubEngine) -> None:
    """[if] playlist_add_tracks("42", ["sidA"], position=3) is called [then] the engine gets one POST items:add with those fields and the tool returns the answered body, [else stop]."""
    result = asyncio.run(
        _server(stub.lock).call_tool(
            "playlist_add_tracks", {"playlist_id": "42", "stable_ids": ["sidA"], "position": 3}
        )
    )
    assert stub.calls == [("POST", "/api/v1/playlists/42/items:add", {"stable_ids": ["sidA"], "position": 3})]
    assert isinstance(result, CallToolResult) and result.structured_content == ADDED


def test_remove_tracks_posts_item_ids(stub: StubEngine) -> None:
    """[if] playlist_remove_tracks("42", ["9"]) is called [then] the engine gets one POST items:remove with item_ids, [else stop]."""
    stub.answer = (200, {"playlist_id": "42", "name": "Set"})
    asyncio.run(_server(stub.lock).call_tool("playlist_remove_tracks", {"playlist_id": "42", "item_ids": ["9"]}))
    assert stub.calls == [("POST", "/api/v1/playlists/42/items:remove", {"item_ids": ["9"]})]


@pytest.mark.parametrize("status", [404, 413])
@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("playlist_add_tracks", {"playlist_id": "42", "stable_ids": ["sidA"]}),
        ("playlist_remove_tracks", {"playlist_id": "42", "item_ids": ["9"]}),
    ],
)
def test_a_refusal_is_a_tool_error_with_status_and_detail(
    stub: StubEngine, status: int, tool: str, arguments: dict[str, Any]
) -> None:
    """[if] the route answers 404 or 413 [then] the tool raises a tool error carrying status_code and the route's detail, never an empty success, [else stop]."""
    stub.answer = (status, {"detail": f"refused with {status}"})
    with pytest.raises(ToolError) as refused:
        asyncio.run(_server(stub.lock).call_tool(tool, arguments))
    document = _refusal(refused.value, tool)
    assert document["status_code"] == status
    assert document["detail"] == f"refused with {status}"


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("playlist_save_order", {"playlist_id": "42", "by": "bpm"}),
        ("playlist_add_tracks", {"playlist_id": "42", "stable_ids": ["sidA"]}),
        ("playlist_remove_tracks", {"playlist_id": "42", "item_ids": ["9"]}),
    ],
)
def test_no_engine_lock_is_the_shared_engine_not_running_error(
    tmp_path: Path, tool: str, arguments: dict[str, Any]
) -> None:
    """[if] no engine lock resolves [then] both tools raise the shared engine_not_running error, exactly as playlist_save_order does, [else stop]."""
    with pytest.raises(ToolError) as refused:
        asyncio.run(_server(tmp_path / "missing.lock").call_tool(tool, arguments))
    document = _refusal(refused.value, tool)
    assert document["error"] == "engine_not_running"
    assert document["lock_path"] == str(tmp_path / "missing.lock")
