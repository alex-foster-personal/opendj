"""``opendj set create`` and MCP ``set_create``: twins of ``POST /api/v1/playlists/{id}/sets``.

A stub engine on a real socket records each request and answers with the
route's documented shapes, so the tests see exactly what each twin sends.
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

CREATED = {
    "id": 5,
    "playlist_id": "42",
    "name": "Friday warmup",
    "play_count": 0,
    "entries": [],
    "parts": [],
    "created_at": "2026-11-16T21:00:00Z",
    "updated_at": "2026-11-16T21:00:00Z",
    "runs": None,
}


@dataclass
class StubEngine:
    status: int = 201
    body: Any = field(default_factory=lambda: CREATED)
    requests: list[tuple[str, str, Any]] = field(default_factory=list)


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubEngine]:
    stub = StubEngine()

    class Answer(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            stub.requests.append((self.command, self.path, json.loads(self.rfile.read(length) or b"null")))
            payload = json.dumps(stub.body).encode()
            self.send_response(stub.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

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


def _call_tool(arguments: dict[str, Any]) -> Any:
    server = MCPServer("set-create-test")
    mcp_set_tools.register_set_tools(
        server, lock_path=lambda: None, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    return asyncio.run(server.call_tool("set_create", arguments))


def _structured(result: Any) -> Any:
    """The tool's return value, whichever shape this SDK's ``call_tool`` hands back."""
    if isinstance(result, tuple):
        return result[1].get("result", result[1])
    return getattr(result, "structured_content", result)


@pytest.mark.requirement("AGENT-15475")
def test_cli_create_sends_the_play_order_only_when_given(
    engine: StubEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] `opendj set create 42 "Friday warmup"` runs with or without --from-play-order [then] the body carries from_play_order only when given and the verb prints the set, [else stop]."""
    assert main(["set", "create", "42", "Friday warmup", "--from-play-order", "po-7"]) == 0
    assert main(["set", "create", "42", "Friday warmup"]) == 0

    assert engine.requests == [
        ("POST", "/api/v1/playlists/42/sets", {"name": "Friday warmup", "from_play_order": "po-7"}),
        ("POST", "/api/v1/playlists/42/sets", {"name": "Friday warmup"}),
    ]
    assert "created set 5 'Friday warmup' from playlist 42" in capsys.readouterr().out


@pytest.mark.requirement("AGENT-15475")
def test_mcp_set_create_sends_parts_and_returns_the_created_set(engine: StubEngine) -> None:
    """[if] set_create("42", "Friday warmup", parts=[3, 4]) is called [then] the route gets parts [3, 4] and the tool returns the 201 body, [else stop]."""
    result = _call_tool({"playlist_id": "42", "name": "Friday warmup", "parts": [3, 4]})

    assert engine.requests == [("POST", "/api/v1/playlists/42/sets", {"name": "Friday warmup", "parts": [3, 4]})]
    assert _structured(result) == CREATED


@pytest.mark.requirement("AGENT-15475")
@pytest.mark.parametrize(
    ("status", "detail"),
    [
        (404, {"error": "not_found", "message": "no play order po-9 for playlist 42"}),
        (422, {"error": "invalid_request", "message": "parts must name components of the playlist"}),
    ],
)
def test_a_refusal_fails_the_verb_and_the_tool_with_the_message(
    engine: StubEngine, capsys: pytest.CaptureFixture[str], status: int, detail: dict[str, str]
) -> None:
    """[if] the route answers 404 or 422 [then] the verb exits non-zero printing the message and the tool raises a tool error with it, [else stop]."""
    engine.status = status
    engine.body = {"detail": detail}

    assert main(["set", "create", "42", "Friday warmup"]) != 0
    assert detail["message"] in capsys.readouterr().err

    with pytest.raises(ToolError) as raised:
        _call_tool({"playlist_id": "42", "name": "Friday warmup"})
    assert detail["message"] in str(raised.value)
