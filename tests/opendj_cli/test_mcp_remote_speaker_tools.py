"""MCP ``remote_speaker_*`` tools: typed twins of the remote speaker routes.

The tools are registered on a real MCP server and called the way the SDK
calls them. A stub engine on a real socket records each request and answers
with the routes' documented shapes and refusals.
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

from apps.opendj_cli import mcp_remote_tools
from apps.opendj_cli.mcp_sdk import MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error, create_server
from apps.opendj_cli.remote_cli import REMOTE_VERB_NAMES

LINKED = {
    "status": "linked",
    "address": "192.168.1.20:47800",
    "error": None,
    "linked_at": "2026-11-16T21:00:00Z",
    "link_id": "0123456789abcdef",
}


@dataclass
class StubEngine:
    status: int = 200
    body: Any = field(default_factory=dict)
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
    monkeypatch.setattr(mcp_remote_tools, "resolve_origin", lambda lock_path: SimpleNamespace(base_url=base_url))
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def _call(tool: str, arguments: dict[str, Any]) -> Any:
    server = MCPServer("remote-speaker-test")
    mcp_remote_tools.register_remote_tools(
        server, lock_path=lambda: None, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    return asyncio.run(server.call_tool(tool, arguments))


def _structured(result: Any) -> Any:
    """The tool's return value, whichever shape this SDK's ``call_tool`` hands back."""
    if isinstance(result, tuple):
        return result[1].get("result", result[1])
    return getattr(result, "structured_content", result)


@pytest.mark.requirement("AGENT-15473")
def test_send_posts_address_and_code_and_returns_the_link_state(engine: StubEngine) -> None:
    """[if] remote_speaker_send runs against an engine [then] one POST link carries address and code and the tool returns the link state, [else stop]."""
    engine.body = LINKED

    result = _call("remote_speaker_send", {"address": "192.168.1.20:47800", "code": "123456"})

    assert engine.requests == [
        (
            "POST",
            "/api/v1/performance/remote-speaker/link",
            {"address": "192.168.1.20:47800", "code": "123456"},
        )
    ]
    assert _structured(result) == LINKED


@pytest.mark.requirement("AGENT-15473")
@pytest.mark.parametrize(
    ("status", "detail"),
    [(403, "the speaker refused the code"), (409, "already linking to 192.168.1.20:47800")],
)
def test_a_refusal_is_a_tool_error_with_status_and_detail(engine: StubEngine, status: int, detail: str) -> None:
    """[if] the route answers 403 or 409 [then] the tool raises a tool error carrying status_code and detail, [else stop]."""
    engine.status = status
    engine.body = {"detail": detail}

    with pytest.raises(ToolError) as raised:
        _call("remote_speaker_send", {"address": "192.168.1.20:47800", "code": "123456"})

    # The SDK prefixes "Error executing tool <name>: " to the error document.
    text = str(raised.value)
    document = json.loads(text[text.index("{") :])
    assert document["error"] == "request_failed"
    assert document["status_code"] == status
    assert detail in document["detail"]


@pytest.mark.requirement("AGENT-15473")
def test_the_phone_remote_tools_keep_their_names_beside_the_speaker_tools() -> None:
    """[if] the server is built [then] the five remote_* tools keep their names and the speaker tools are added, [else stop]."""
    tools = {tool.name: tool.annotations for tool in asyncio.run(create_server().list_tools())}

    assert {f"remote_{verb}" for verb in REMOTE_VERB_NAMES} <= set(tools)
    assert REMOTE_VERB_NAMES == ("start", "stop", "status", "rotate", "forget")
    speaker = {name for name in tools if name.startswith("remote_speaker_")}
    assert speaker == {
        "remote_speaker_start",
        "remote_speaker_stop",
        "remote_speaker_status",
        "remote_speaker_send",
        "remote_speaker_unlink",
        "remote_speaker_link_status",
    }
    assert tools["remote_speaker_status"].read_only_hint is True
    assert tools["remote_speaker_link_status"].read_only_hint is True
    assert tools["remote_speaker_send"].read_only_hint is False
