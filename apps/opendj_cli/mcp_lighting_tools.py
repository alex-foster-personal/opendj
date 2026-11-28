"""MCP lighting tools: the scene catalog and the current look (issue #11779, MCP parity).

On the pattern of :mod:`apps.opendj_cli.mcp_energy_tools`: each tool is one GET to the running
engine's ``/api/v1/lighting`` routes, so MCP returns the same documents as REST and the CLI. A
non-2xx answer (409 while ``lighting.output`` is off) is a tool error carrying the engine's code
and detail, never an empty result; no engine is ``engine_not_running``. Registration in
``mcp_server.py`` is a follow-up.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli.mcp_safety import engine_error_code
from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin

_READ_ONLY = ToolAnnotations(read_only_hint=True)
LIGHTING_PATH = "/api/v1/lighting"
TIMEOUT_S = 10.0


def register_lighting_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    """Register the read-only ``lighting_scenes_list`` and ``lighting_look_get`` tools on ``server``."""

    def get(path: str) -> Any:
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            with httpx.Client(timeout=TIMEOUT_S) as client:
                response = client.get(f"{origin.base_url}{LIGHTING_PATH}{path}")
        except httpx.TransportError as error:
            raise tool_error(
                {"error": "engine_unreachable", "message": str(error), "origin": origin.base_url}
            ) from error
        try:
            body = response.json()
        except ValueError:
            body = None
        if not response.is_success:
            detail = body.get("detail") if isinstance(body, dict) else None
            code = engine_error_code(detail, response.status_code)
            raise tool_error({"error": code, "status_code": response.status_code, "detail": detail or body})
        if body is None:
            raise tool_error(
                {"error": "engine_bad_response", "status_code": response.status_code, "text": response.text[:500]}
            )
        return body

    @server.tool(annotations=_READ_ONLY)
    def lighting_scenes_list() -> dict[str, Any]:
        """The lighting scene catalog, in the engine's order (``GET /api/v1/lighting/scenes``).

        Refused (409) while ``lighting.output`` is off.
        """
        scenes = get("/scenes")
        if not isinstance(scenes, list):
            raise tool_error({"error": "engine_bad_response", "body": scenes})
        return {"scenes": scenes}

    @server.tool(annotations=_READ_ONLY)
    def lighting_look_get() -> dict[str, Any]:
        """The look the lighting runtime is showing now (``GET /api/v1/lighting/look``).

        Refused (409) while ``lighting.output`` is off.
        """
        look = get("/look")
        if not isinstance(look, dict):
            raise tool_error({"error": "engine_bad_response", "body": look})
        return look
