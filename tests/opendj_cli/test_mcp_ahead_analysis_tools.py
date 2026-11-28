"""MCP ``ahead_analysis_*`` tools: twins of the ahead-analysis drain routes (NATIVE-21).

The tools are registered on a real MCP server and called the way the SDK
calls them. A stub engine on a real socket records each request and answers
with the routes' documented bodies or a refusal.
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

from apps.opendj_cli import mcp_enrichment_tools
from apps.opendj_cli.mcp_sdk import MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error

COVERAGE = {"lanes": {"beatgrid": {"ready": 120, "total": 140, "failed": 2}}, "running": True}


@dataclass
class StubEngine:
    status: int = 200
    body: Any = field(default_factory=lambda: COVERAGE)
    requests: list[tuple[str, str]] = field(default_factory=list)


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubEngine]:
    stub = StubEngine()

    class Answer(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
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
    monkeypatch.setattr(mcp_enrichment_tools, "resolve_origin", lambda lock_path: SimpleNamespace(base_url=base_url))
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def _server() -> MCPServer:
    server = MCPServer("ahead-analysis-test")
    mcp_enrichment_tools.register_enrichment_tools(
        server, lock_path=lambda: None, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    return server


def _structured(result: Any) -> Any:
    """The tool's return value, whichever shape this SDK's ``call_tool`` hands back."""
    if isinstance(result, tuple):
        return result[1].get("result", result[1])
    return getattr(result, "structured_content", result)


@pytest.mark.requirement("NATIVE-15772")
def test_coverage_reads_the_route_once_and_is_read_only(engine: StubEngine) -> None:
    """[if] ahead_analysis_coverage() is called [then] the engine gets exactly one GET ahead-analysis/coverage and the tool returns the body unchanged, read-only, [else stop]."""
    server = _server()
    result = asyncio.run(server.call_tool("ahead_analysis_coverage", {}))

    assert engine.requests == [("GET", "/api/v1/ahead-analysis/coverage")]
    assert _structured(result) == COVERAGE
    annotations = {tool.name: tool.annotations for tool in asyncio.run(server.list_tools())}
    assert annotations["ahead_analysis_coverage"].read_only_hint is True


@pytest.mark.requirement("NATIVE-15772")
def test_bump_path_quotes_the_stable_id(engine: StubEngine) -> None:
    """[if] ahead_analysis_bump("sid/A") is called [then] the engine gets POST ahead-analysis/bump/sid%2FA and nothing else, [else stop]."""
    engine.body = {"ok": True, "stable_id": "sid/A"}

    asyncio.run(_server().call_tool("ahead_analysis_bump", {"stable_id": "sid/A"}))

    assert engine.requests == [("POST", "/api/v1/ahead-analysis/bump/sid%2FA")]


@pytest.mark.requirement("NATIVE-15772")
def test_a_refusal_is_a_tool_error_and_enrichment_tools_are_unchanged(engine: StubEngine) -> None:
    """[if] the engine answers non-2xx [then] the tool raises a tool error with status and detail, and the enrichment tools still reach ingest/enrichment, [else stop]."""
    engine.status = 503
    engine.body = {"detail": {"code": "AHEAD_ANALYSIS_OFF", "message": "the drain is not running"}}
    with pytest.raises(ToolError) as refused:
        asyncio.run(_server().call_tool("ahead_analysis_retry", {}))
    assert '"status_code": 503' in str(refused.value)
    assert "AHEAD_ANALYSIS_OFF" in str(refused.value)

    engine.status = 200
    engine.body = {"batches": []}
    engine.requests.clear()
    server = _server()
    asyncio.run(server.call_tool("ingest_enrichment_status", {}))
    asyncio.run(server.call_tool("ingest_enrichment_rerun", {"batch_id": "b1"}))
    assert engine.requests == [
        ("GET", "/api/v1/ingest/enrichment"),
        ("POST", "/api/v1/ingest/enrichment/rerun"),
    ]
