"""MCP stem_plan, stem_estimate, stem_live_capability, stem_bulk_hydrate and stem_index_build (issue #15666).

[if] an agent calls a stems parity tool [then] the engine receives exactly one request on the named route and the tool returns its body unchanged, [else stop].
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
from apps.opendj_cli.mcp_stems_tools import register_stems_tools

pytestmark = pytest.mark.requirement("STEM-16067")

BODY = {"answer": "unchanged", "rows": [1, 2, 3]}
READS = ("stem_plan", "stem_estimate", "stem_live_capability")
WRITES = ("stem_bulk_hydrate", "stem_index_build")


@dataclass
class StubEngine:
    lock: Path
    calls: list[tuple[str, str, Any]] = field(default_factory=list)
    answer: tuple[int, Any] = (200, BODY)


@pytest.fixture
def stub(tmp_path: Path) -> Iterator[StubEngine]:
    engine = StubEngine(lock=tmp_path / ".engine.lock")

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            sent = json.loads(self.rfile.read(length)) if length else None
            engine.calls.append((self.command, self.path, sent))
            status, body = engine.answer
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_PUT = _answer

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
    server = MCPServer("stems-test")
    register_stems_tools(server, lock_path=lambda: lock, tool_error=_tool_error, engine_not_running=_engine_not_running)
    return server


def _call(lock: Path, tool: str, arguments: dict[str, Any]) -> Any:
    result = asyncio.run(_server(lock).call_tool(tool, arguments))
    assert isinstance(result, CallToolResult)
    return result.structured_content


def _refusal(error: ToolError, tool: str) -> dict[str, Any]:
    return json.loads(str(error).removeprefix(f"Error executing tool {tool}: "))


def _annotations() -> dict[str, Any]:
    return {tool.name: tool.annotations for tool in asyncio.run(create_server().list_tools())}


def test_reads_get_their_route_once_return_the_body_and_are_read_only(stub: StubEngine) -> None:
    """[if] stem_plan(tier="M"), stem_estimate(seconds=300) and stem_live_capability() are called [then] one GET each, the body unchanged, all three read-only, [else stop]."""
    assert _call(stub.lock, "stem_plan", {"tier": "M"}) == BODY
    assert _call(stub.lock, "stem_estimate", {"seconds": 300}) == BODY
    assert _call(stub.lock, "stem_live_capability", {}) == BODY
    assert stub.calls == [
        ("GET", "/api/v1/stems/plan?tier=M", None),
        ("GET", "/api/v1/stems/estimate?seconds=300", None),
        ("GET", "/api/v1/stems/live-capability", None),
    ]
    annotations = _annotations()
    for name in READS:
        assert annotations[name] is not None and annotations[name].read_only_hint is True


def test_writes_post_their_body_and_are_not_read_only(stub: StubEngine) -> None:
    """[if] stem_bulk_hydrate(budget_bytes=1000000, playlist="Friday") and stem_index_build(publish=True) are called [then] each POSTs its body, and neither is read-only, [else stop]."""
    assert _call(stub.lock, "stem_bulk_hydrate", {"budget_bytes": 1000000, "playlist": "Friday"}) == BODY
    assert _call(stub.lock, "stem_index_build", {"publish": True}) == BODY
    assert stub.calls == [
        (
            "POST",
            "/api/v1/stems/bulk-hydrate",
            {"playlist": "Friday", "budget_bytes": 1000000, "include_reserved": False},
        ),
        ("POST", "/api/v1/stems/index/build", {"publish": True}),
    ]
    annotations = _annotations()
    for name in WRITES:
        assert annotations[name] is None or annotations[name].read_only_hint is not True


CALLS = [
    ("stem_plan", {"tier": "M"}),
    ("stem_estimate", {"seconds": 300}),
    ("stem_live_capability", {}),
    ("stem_bulk_hydrate", {"budget_bytes": 1000000, "playlist": "Friday"}),
    ("stem_index_build", {"publish": True}),
]


@pytest.mark.parametrize("status", [404, 409, 422])
@pytest.mark.parametrize(("tool", "arguments"), CALLS)
def test_a_refused_route_is_a_tool_error_with_its_code(
    stub: StubEngine, status: int, tool: str, arguments: dict[str, Any]
) -> None:
    """[if] the route answers 404, 409 or 422 [then] the tool raises the shared tool error carrying that code, never an empty success, [else stop]."""
    stub.answer = (status, {"detail": "refused here"})
    with pytest.raises(ToolError) as refused:
        asyncio.run(_server(stub.lock).call_tool(tool, arguments))
    document = _refusal(refused.value, tool)
    assert document["status_code"] == status
    assert "refused here" in document["body"]


@pytest.mark.parametrize(("tool", "arguments"), CALLS)
def test_no_engine_lock_is_engine_not_running(tmp_path: Path, tool: str, arguments: dict[str, Any]) -> None:
    """[if] no engine lock resolves [then] the tool raises the engine-not-running error, never an empty success, [else stop]."""
    with pytest.raises(ToolError) as refused:
        asyncio.run(_server(tmp_path / "missing.lock").call_tool(tool, arguments))
    assert _refusal(refused.value, tool)["error"] == "engine_not_running"
