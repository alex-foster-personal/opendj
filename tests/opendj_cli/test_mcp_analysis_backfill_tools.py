"""MCP ``analysis_backfill_*`` tools: enqueue, watch, cancel and resume a re-analysis batch (issue #15898).

The tools are registered on a real MCP server and called the way the SDK
calls them. A stub engine on a real socket records each request and answers
with the routes' documented bodies or a refusal.

[if] an agent drives a backfill batch [then] each tool sends one request to /api/v1/analysis/backfill and a refusal is a tool error, [else stop].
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

from apps.opendj_cli import mcp_enrichment_tools
from apps.opendj_cli.mcp_sdk import MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error
from apps.opendj_cli.origin import EngineNotRunning

pytestmark = pytest.mark.requirement("NATIVE-16085")

PLAN = {
    "batch_id": "b1",
    "offered": 1,
    "admitted": 1,
    "refused": 0,
    "workers": 2,
    "band": "green",
    "memory_model": {"source": "measured"},
}


@dataclass
class StubEngine:
    status: int = 200
    body: Any = field(default_factory=lambda: PLAN)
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

        do_GET = do_POST = _answer

        def log_message(self, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(mcp_enrichment_tools, "resolve_origin", lambda lock_path: SimpleNamespace(base_url=base_url))
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def _server() -> MCPServer:
    server = MCPServer("analysis-backfill-test")
    mcp_enrichment_tools.register_enrichment_tools(
        server, lock_path=lambda: None, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    return server


def _structured(result: Any) -> Any:
    """The tool's return value, whichever shape this SDK's ``call_tool`` hands back."""
    if isinstance(result, tuple):
        return result[1].get("result", result[1])
    return getattr(result, "structured_content", result)


def test_enqueue_posts_the_plan_request_once_and_returns_the_body(engine: StubEngine) -> None:
    """[if] analysis_backfill_enqueue(["sidA"], "key", "own_key.essentia") is called [then] the engine gets one POST analysis/backfill/enqueue with stable_ids, lane, backend, note null and drain false, and the tool returns the 201 body unchanged, [else stop]."""
    engine.status = 201
    arguments = {"stable_ids": ["sidA"], "lane": "key", "backend": "own_key.essentia"}
    result = asyncio.run(_server().call_tool("analysis_backfill_enqueue", arguments))

    assert engine.requests == [
        (
            "POST",
            "/api/v1/analysis/backfill/enqueue",
            {"stable_ids": ["sidA"], "lane": "key", "backend": "own_key.essentia", "note": None, "drain": False},
        )
    ]
    assert _structured(result) == PLAN


def test_progress_batches_cancel_and_resume_hit_their_routes_and_only_reads_are_read_only(
    engine: StubEngine,
) -> None:
    """[if] progress("b1"), batches(), cancel("b1") and resume("b1") are called [then] the engine gets GET progress?batch_id=b1, GET batches?limit=20, POST cancel and POST resume with {batch_id: b1}, the two reads are read-only and the three writes are not, [else stop]."""
    engine.body = {"batch_id": "b1"}
    server = _server()
    for tool, arguments in (
        ("analysis_backfill_progress", {"batch_id": "b1"}),
        ("analysis_backfill_batches", {}),
        ("analysis_backfill_cancel", {"batch_id": "b1"}),
        ("analysis_backfill_resume", {"batch_id": "b1"}),
    ):
        assert _structured(asyncio.run(server.call_tool(tool, arguments))) == {"batch_id": "b1"}

    assert engine.requests == [
        ("GET", "/api/v1/analysis/backfill/progress?batch_id=b1", None),
        ("GET", "/api/v1/analysis/backfill/batches?limit=20", None),
        ("POST", "/api/v1/analysis/backfill/cancel", {"batch_id": "b1"}),
        ("POST", "/api/v1/analysis/backfill/resume", {"batch_id": "b1"}),
    ]
    annotations = {tool.name: tool.annotations for tool in asyncio.run(server.list_tools())}
    for name in ("analysis_backfill_progress", "analysis_backfill_batches"):
        assert annotations[name].read_only_hint is True
    for name in ("analysis_backfill_enqueue", "analysis_backfill_cancel", "analysis_backfill_resume"):
        assert annotations[name].read_only_hint is False


@pytest.mark.parametrize(("status", "code"), [(404, "no_such_batch"), (422, "queue_refused")])
def test_a_refusal_or_no_engine_is_a_tool_error(
    engine: StubEngine, monkeypatch: pytest.MonkeyPatch, status: int, code: str
) -> None:
    """[if] the route answers 404 or 422, or no engine lock resolves [then] the tool raises the shared tool error carrying the route's code, or engine_not_running, never an empty success, [else stop]."""
    engine.status = status
    engine.body = {"detail": {"code": code, "message": "refused"}}
    with pytest.raises(ToolError) as refused:
        asyncio.run(_server().call_tool("analysis_backfill_resume", {"batch_id": "b1"}))
    assert code in str(refused.value)
    assert f'"status_code": {status}' in str(refused.value)

    def no_engine(lock_path: object) -> None:
        raise EngineNotRunning("the engine is not running", Path("/nonexistent/.engine.lock"))

    monkeypatch.setattr(mcp_enrichment_tools, "resolve_origin", no_engine)
    with pytest.raises(ToolError) as missing:
        asyncio.run(_server().call_tool("analysis_backfill_progress", {"batch_id": "b1"}))
    assert "engine_not_running" in str(missing.value)
