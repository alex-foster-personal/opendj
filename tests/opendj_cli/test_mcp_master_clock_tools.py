"""MCP master_clock over the real route.

[if] master_clock differs from GET /api/v1/master-clock [then] agents time moves on a different grid, [else stop].
[if] no engine runs [then] master_clock is engine_not_running, never an empty clock, [else stop]."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.opendj_cli import mcp_master_clock_tools
from apps.opendj_cli.mcp_sdk import MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error
from apps.shared.telemetry import MIRROR_RECEIVED_MONOTONIC_KEY
from apps.webui.server.routes import master_clock

pytestmark = pytest.mark.requirement("DECKUX-16567")


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(master_clock.router, prefix="/api/v1")
    app.state.ui_mirror = {"client_open": True, MIRROR_RECEIVED_MONOTONIC_KEY: time.monotonic()}
    return app


def _tools(monkeypatch: pytest.MonkeyPatch, app: FastAPI | None, lock: Path) -> MCPServer:
    if app is not None:
        monkeypatch.setattr(
            mcp_master_clock_tools, "resolve_origin", lambda _lock: SimpleNamespace(base_url="http://testserver")
        )
        monkeypatch.setattr(mcp_master_clock_tools.httpx, "Client", lambda timeout: TestClient(app))
    server = MCPServer("master-clock-test")
    mcp_master_clock_tools.register_master_clock_tools(
        server, lock_path=lambda: lock, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    return server


def test_master_clock_equals_the_route(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = _app()
    rest = TestClient(app).get("/api/v1/master-clock").json()
    got = asyncio.run(
        _tools(monkeypatch, app, tmp_path / ".engine.lock").call_tool("master_clock", {})
    ).structured_content
    assert got["reason"] == rest["reason"] == "mirror_unversioned"
    assert {k: v for k, v in got.items() if k != "sample_age_ms"} == {
        k: v for k, v in rest.items() if k != "sample_age_ms"
    }


def test_no_engine_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MUSIC_DJ_BACKEND_PORT", raising=False)
    server = _tools(monkeypatch, None, tmp_path / "missing.engine.lock")
    with pytest.raises(ToolError):
        asyncio.run(server.call_tool("master_clock", {}))
