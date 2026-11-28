"""``opendj set create --ids`` / ``set order`` and MCP ``set_create(stable_ids)`` / ``set_order`` (SET-16245).

A stub engine on a real socket records each request, so the tests see exactly
what each twin sends to ``POST .../sets`` and ``PUT .../sets/{id}/entries``.

[if] a CLI verb or MCP tool names an order of stable_ids [then] the route gets exactly that list, [else stop].
[if] the route refuses unknown tracks [then] the verb exits non-zero and the tool raises, [else stop].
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

from apps.opendj_cli import api_cli, mcp_set_tools, set_cli
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.mcp_sdk import MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error

pytestmark = pytest.mark.requirement("SET-16245")

ORDERED = {
    "id": 5,
    "playlist_id": "42",
    "name": "Hour",
    "play_count": 0,
    "entries": [{"stable_id": "b", "position": 0}, {"stable_id": "a", "position": 1}],
    "parts": [],
    "created_at": "2026-11-18T18:00:00Z",
    "updated_at": "2026-11-18T18:00:00Z",
    "runs": None,
    "previous_stable_ids": ["a", "b"],
}


@dataclass
class StubEngine:
    status: int = 200
    body: Any = field(default_factory=lambda: ORDERED)
    requests: list[tuple[str, str, Any]] = field(default_factory=list)


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubEngine]:
    stub = StubEngine()

    class Answer(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            stub.requests.append((self.command, self.path, json.loads(self.rfile.read(length) or b"null")))
            payload = json.dumps(stub.body).encode()
            self.send_response(stub.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_POST = _answer
        do_PUT = _answer

        def log_message(self, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(
        set_cli,
        "resolve_backend_base_url",
        lambda environ=None, lock_path=None: api_cli._BackendTarget(base_url=base_url),
    )
    monkeypatch.setattr(mcp_set_tools, "resolve_origin", lambda lock_path: SimpleNamespace(base_url=base_url))
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def _call_tool(name: str, arguments: dict[str, Any]) -> Any:
    server = MCPServer("set-order-test")
    mcp_set_tools.register_set_tools(
        server, lock_path=lambda: None, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    result = asyncio.run(server.call_tool(name, arguments))
    if isinstance(result, tuple):
        return result[1].get("result", result[1])
    return getattr(result, "structured_content", result)


def test_cli_create_with_ids_sends_that_order(engine: StubEngine) -> None:
    """[if] `opendj set create 42 Hour --ids b,a` runs [then] the body carries stable_ids [b, a], [else stop]."""
    assert main(["set", "create", "42", "Hour", "--ids", "b,a"]) == 0
    assert engine.requests == [("POST", "/api/v1/playlists/42/sets", {"name": "Hour", "stable_ids": ["b", "a"]})]


def test_cli_order_puts_the_ids_and_prints_the_undo(engine: StubEngine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] `opendj set order 42 5 b,a` runs [then] it PUTs entries and prints the undo call with the old order, [else stop]."""
    assert main(["set", "order", "42", "5", "b,a"]) == 0
    assert engine.requests == [("PUT", "/api/v1/playlists/42/sets/5/entries", {"stable_ids": ["b", "a"]})]
    assert "undo: opendj set order 42 5 a,b" in capsys.readouterr().out


@pytest.mark.parametrize(
    "args", [["set", "order", "42", "5"], ["set", "order", "42", "x", "a"], ["set", "order", "42", "5", "a,,b"]]
)
def test_cli_order_bad_usage_sends_nothing(engine: StubEngine, args: list[str]) -> None:
    """[if] set order lacks ids, has a non-integer set id or an empty id [then] it exits non-zero and sends nothing, [else stop]."""
    assert main(args) != 0
    assert engine.requests == []


def test_mcp_create_and_order_send_the_ids(engine: StubEngine) -> None:
    """[if] set_create(stable_ids) then set_order are called [then] the routes get those ids and the tool returns the body, [else stop]."""
    _call_tool("set_create", {"playlist_id": "42", "name": "Hour", "stable_ids": ["b", "a"]})
    result = _call_tool("set_order", {"playlist_id": "42", "set_id": 5, "stable_ids": ["b", "a"]})
    assert engine.requests == [
        ("POST", "/api/v1/playlists/42/sets", {"name": "Hour", "stable_ids": ["b", "a"]}),
        ("PUT", "/api/v1/playlists/42/sets/5/entries", {"stable_ids": ["b", "a"]}),
    ]
    assert result["previous_stable_ids"] == ["a", "b"]


def test_unknown_tracks_fail_the_verb_and_the_tool(engine: StubEngine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] the route answers 422 unknown_tracks [then] the verb exits non-zero naming the id and the tool raises, [else stop]."""
    engine.status = 422
    engine.body = {"detail": {"error": "unknown_tracks", "message": "not tracks of playlist 42: zz"}}
    assert main(["set", "order", "42", "5", "zz"]) != 0
    assert "zz" in capsys.readouterr().err
    with pytest.raises(ToolError, match="unknown_tracks"):
        _call_tool("set_order", {"playlist_id": "42", "set_id": 5, "stable_ids": ["zz"]})
