"""MCP lighting_scenes_list and lighting_look_get over the real lighting router (issue #11779).

[if] the MCP lighting tools differ from REST, or return empty for a refusal or a missing engine [then] agents misread the lights, [else stop].
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.feature_flags import load_flags
from apps.lighting.contract import LIGHTING_FLAG_ID, ClockSnapshot
from apps.lighting.http import bind_lighting_runtime, router
from apps.lighting.runtime import LightingRuntime
from apps.opendj_cli import mcp_lighting_tools
from apps.opendj_cli.mcp_sdk import MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error


def _app(tmp_path: Path, *, output_on: bool) -> FastAPI:
    flag_dir = tmp_path / "flags"
    flag_dir.mkdir()
    if output_on:
        (flag_dir / "feature-flags.json").write_text(json.dumps({LIGHTING_FLAG_ID: True}))
    app = FastAPI()
    app.state.feature_flags = load_flags(flag_dir)
    bind_lighting_runtime(app, LightingRuntime(clock_provider=lambda: ClockSnapshot("master", "1", frozenset({"1"}))))
    app.include_router(router, prefix="/api/v1")
    return app


def _tools(monkeypatch: pytest.MonkeyPatch, app: FastAPI | None, lock: Path) -> MCPServer:
    """An MCPServer with the lighting tools, wired to `app`; with None, the real origin lookup finds no engine at `lock`."""
    if app is not None:
        monkeypatch.setattr(
            mcp_lighting_tools, "resolve_origin", lambda _lock: SimpleNamespace(base_url="http://testserver")
        )
        monkeypatch.setattr(mcp_lighting_tools.httpx, "Client", lambda timeout: TestClient(app))
    server = MCPServer("lighting-tools-test")
    mcp_lighting_tools.register_lighting_tools(
        server, lock_path=lambda: lock, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    return server


def _call(server: MCPServer, name: str):
    return asyncio.run(server.call_tool(name, {})).structured_content


def test_scenes_list_matches_the_rest_route_in_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] lighting_scenes_list runs with lighting.output on [then] its ids equal GET /api/v1/lighting/scenes ids in order, [else stop]."""
    app = _app(tmp_path, output_on=True)
    rest = TestClient(app).get("/api/v1/lighting/scenes").json()
    assert rest, "the scene catalog is not empty"
    scenes = _call(_tools(monkeypatch, app, tmp_path / ".engine.lock"), "lighting_scenes_list")["scenes"]
    assert [s["id"] for s in scenes] == [s["id"] for s in rest]


def test_look_get_equals_the_rest_look(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] lighting_look_get runs [then] its result equals the GET /api/v1/lighting/look JSON, [else stop]."""
    app = _app(tmp_path, output_on=True)
    rest = TestClient(app).get("/api/v1/lighting/look").json()
    assert _call(_tools(monkeypatch, app, tmp_path / ".engine.lock"), "lighting_look_get") == rest


@pytest.mark.parametrize("tool", ["lighting_scenes_list", "lighting_look_get"])
def test_output_off_or_no_engine_is_a_tool_error_never_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    """[if] lighting.output is off, or no engine answers [then] each tool raises a ToolError naming the 409 or engine_not_running, [else stop]."""
    off = _tools(monkeypatch, _app(tmp_path, output_on=False), tmp_path / ".engine.lock")
    with pytest.raises(ToolError) as refused:
        asyncio.run(off.call_tool(tool, {}))
    document = json.loads(str(refused.value).removeprefix(f"Error executing tool {tool}: "))
    assert (document["error"], document["status_code"]) == ("flag_disabled", 409)

    monkeypatch.undo()
    gone = _tools(monkeypatch, None, tmp_path / "no-engine" / ".engine.lock")
    with pytest.raises(ToolError) as absent:
        asyncio.run(gone.call_tool(tool, {}))
    assert json.loads(str(absent.value).removeprefix(f"Error executing tool {tool}: "))["error"] == "engine_not_running"
