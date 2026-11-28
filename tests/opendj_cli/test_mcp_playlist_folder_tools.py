"""MCP playlist_new and playlist_move against a stub engine and the real engine (issues #15607, #15997).

[if] an agent calls playlist_new or playlist_move [then] the engine receives one POST /playlists or one organization PUT and a refusal is a tool error, [else stop].
[if] the tools run against the real engine routes [then] they succeed and the tree reads back placed, [else stop].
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

import httpx
import pytest
import uvicorn

from apps.opendj_cli.mcp_playlist_folder_tools import register_playlist_folder_tools
from apps.opendj_cli.mcp_sdk import CallToolResult, MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error, create_server
from apps.shared.state import db as state_db
from apps.shared.state.events import FakeEventBus
from apps.shared.state.writer import StateWriter
from apps.webui.server.app import create_app
from apps.webui.server.routes import playlist_write
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("LIBORG-15994")

CREATED = {"playlist_id": "p9", "name": "Violins", "parent_id": "f1", "kind": "playlist"}


@dataclass
class StubEngine:
    lock: Path
    calls: list[tuple[str, str, Any]] = field(default_factory=list)
    undo_sessions: list[str | None] = field(default_factory=list)
    answer: tuple[int, Any] = (201, CREATED)


@pytest.fixture
def stub(tmp_path: Path) -> Iterator[StubEngine]:
    engine = StubEngine(lock=tmp_path / ".engine.lock")

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            engine.calls.append((self.command, self.path, json.loads(raw) if raw else None))
            engine.undo_sessions.append(self.headers.get("X-Undo-Session"))
            status, body = engine.answer
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_POST = _answer
        do_PUT = _answer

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
    server = MCPServer("playlist-folder-test")
    register_playlist_folder_tools(
        server, lock_path=lambda: lock, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    return server


def _refusal(error: ToolError, tool: str) -> dict[str, Any]:
    return json.loads(str(error).removeprefix(f"Error executing tool {tool}: "))


def test_playlist_new_posts_name_parent_and_kind_and_returns_the_body(stub: StubEngine) -> None:
    """[if] playlist_new("Violins", parent_id="f1") is called [then] the engine gets one POST /api/v1/playlists with name, parent_id and kind and the tool returns the answered body, [else stop]."""
    result = asyncio.run(_server(stub.lock).call_tool("playlist_new", {"name": "Violins", "parent_id": "f1"}))
    assert stub.calls == [("POST", "/api/v1/playlists", {"name": "Violins", "parent_id": "f1", "kind": "playlist"})]
    assert isinstance(result, CallToolResult) and result.structured_content == CREATED


def test_playlist_move_puts_parent_and_sort_index(stub: StubEngine) -> None:
    """[if] playlist_move("p2", parent_id="f1", sort_index=0) is called [then] the engine gets one organization PUT with those fields, [else stop]."""
    stub.answer = (200, {"row": {"playlist_id": "p2", "parent_id": "f1"}})
    asyncio.run(
        _server(stub.lock).call_tool("playlist_move", {"playlist_id": "p2", "parent_id": "f1", "sort_index": 0})
    )
    assert stub.calls == [("PUT", "/api/v1/playlists/p2/organization", {"parent_id": "f1", "sort_index": 0})]


@pytest.mark.parametrize("status", [409, 422])
@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("playlist_move", {"playlist_id": "p2", "parent_id": "f1", "sort_index": 0}),
        ("playlist_new", {"name": "Violins", "parent_id": "f1"}),
    ],
)
def test_a_refusal_is_a_tool_error_with_status_and_detail(
    stub: StubEngine, status: int, tool: str, arguments: dict[str, Any]
) -> None:
    """[if] the route answers 409 or 422 [then] the tool raises a tool error carrying status_code and the route's detail, never an empty success, [else stop]."""
    stub.answer = (status, {"detail": f"refused with {status}"})
    with pytest.raises(ToolError) as refused:
        asyncio.run(_server(stub.lock).call_tool(tool, arguments))
    document = _refusal(refused.value, tool)
    assert document["status_code"] == status
    assert document["detail"] == f"refused with {status}"


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("playlist_new", {"name": "Violins"}),
        ("playlist_move", {"playlist_id": "p2"}),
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


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [("playlist_new", {"name": "Violins"}), ("playlist_move", {"playlist_id": "p2", "parent_id": "f1"})],
)
@pytest.mark.requirement("LIBORG-16162")
def test_every_write_names_an_undo_session(stub: StubEngine, tool: str, arguments: dict[str, Any]) -> None:
    """[if] either tool writes [then] it sends a non-empty X-Undo-Session, which the organization route requires, [else stop]."""
    asyncio.run(_server(stub.lock).call_tool(tool, arguments))
    assert stub.undo_sessions and all(stub.undo_sessions)


@pytest.mark.requirement("LIBORG-16162")
def test_opendj_mcp_lists_playlist_new_and_playlist_move() -> None:
    """[if] the opendj MCP server starts [then] its tool list includes playlist_new and playlist_move, [else stop]."""
    names = {tool.name for tool in asyncio.run(create_server().list_tools())}
    assert {"playlist_new", "playlist_move"} <= names


# ----- real engine (issue #15997): the stub must not accept what the engine refuses


@dataclass
class RealEngine:
    lock: Path
    base_url: str


@pytest.fixture
def real_engine(tmp_path: Path) -> Iterator[RealEngine]:
    db_path = tmp_path / "state" / "state.db"
    db_path.parent.mkdir()
    conn = state_db.open_rw(db_path)
    StateWriter(conn, bus=FakeEventBus(), actor="test-seed").close()
    conn.close()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    app = create_app(
        backend=SqliteBackend(db_path), state_db_path=str(db_path), mount_frontend=False, enable_cors=False
    )
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(app, log_level="warning"), what="the engine", sockets=[listener]
    )
    port = int(listener.getsockname()[1])
    lock = tmp_path / ".engine.lock"
    lock.write_text(json.dumps({"host": "127.0.0.1", "port": port}), encoding="utf-8")
    try:
        yield RealEngine(lock=lock, base_url=f"http://127.0.0.1:{port}")
    finally:
        server.should_exit = True
        thread.join(timeout=0.5)
        if thread.is_alive():
            server.force_exit = True
            thread.join(timeout=10)
        playlist_write.close_store(app)


def _call(engine: RealEngine, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = asyncio.run(_server(engine.lock).call_tool(tool, arguments))
    assert isinstance(result, CallToolResult) and isinstance(result.structured_content, dict)
    return result.structured_content


@pytest.mark.requirement("LIBORG-16162")
def test_playlist_new_and_move_succeed_against_the_real_engine(real_engine: RealEngine) -> None:
    """[if] playlist_new makes a folder and a sub-list and playlist_move files a loose list, all against the real engine
    [then] every call succeeds and the tree reads back placed under the folder, [else stop]."""
    folder = _call(real_engine, "playlist_new", {"name": "Strings", "kind": "folder"})
    _call(real_engine, "playlist_new", {"name": "Violins", "parent_id": folder["playlist_id"]})
    loose = _call(real_engine, "playlist_new", {"name": "Loose"})
    _call(
        real_engine,
        "playlist_move",
        {"playlist_id": loose["playlist_id"], "parent_id": folder["playlist_id"], "sort_index": 0},
    )
    listed = httpx.get(f"{real_engine.base_url}/api/v1/playlists", params={"availability": "skip"}, timeout=30)
    assert listed.status_code == 200
    by_name = {row["name"]: row for row in listed.json()}
    assert by_name["Strings"]["kind"] == "folder"
    assert by_name["Violins"]["parent_id"] == folder["playlist_id"]
    assert by_name["Loose"]["parent_id"] == folder["playlist_id"]


@pytest.mark.requirement("LIBORG-16162")
def test_the_real_route_refuses_a_write_without_an_undo_session(real_engine: RealEngine) -> None:
    """[if] a raw POST /playlists or organization PUT reaches the real engine with no X-Undo-Session
    [then] it answers 422, so the stub's acceptance is not the engine's, [else stop]."""
    created = _call(real_engine, "playlist_new", {"name": "Target"})
    put = httpx.put(
        f"{real_engine.base_url}/api/v1/playlists/{created['playlist_id']}/organization",
        json={"parent_id": None},
        timeout=30,
    )
    assert put.status_code == 422
    post = httpx.post(
        f"{real_engine.base_url}/api/v1/playlists",
        json={"name": "X", "parent_id": None, "kind": "folder"},
        timeout=30,
    )
    assert post.status_code == 422


@pytest.mark.requirement("LIBORG-16162")
def test_a_real_refusal_is_a_tool_error(real_engine: RealEngine) -> None:
    """[if] playlist_move names a playlist the real engine does not have
    [then] the tool raises playlist_move_refused with the route's 404, [else stop]."""
    with pytest.raises(ToolError) as refused:
        asyncio.run(_server(real_engine.lock).call_tool("playlist_move", {"playlist_id": "nope", "parent_id": None}))
    document = _refusal(refused.value, "playlist_move")
    assert document["error"] == "playlist_move_refused"
    assert document["status_code"] == 404
