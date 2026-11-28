"""MCP tools ``feature_flags_get`` and ``feature_flag_set`` (issue 15163).

Twins of ``opendj flags`` and ``GET``/``PUT /api/v1/flags[/{flag_id}]``. A
non-2xx answer (unknown id, non-boolean, store build profile) is a tool error
carrying the engine's detail. A set takes effect at the next engine start.

-Claude
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin

FLAGS_PATH = "/api/v1/flags"
_TIMEOUT_S = 30.0


def register_feature_flag_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    def _call(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            response = httpx.request(method, f"{origin.base_url}{path}", json=body, timeout=_TIMEOUT_S)
        except httpx.TransportError as error:
            raise tool_error({"error": "engine_unreachable", "message": str(error)}) from error
        if not response.is_success:
            raise tool_error(
                {"error": "engine_error", "status_code": response.status_code, "body": response.text[:500]}
            )
        payload: dict[str, Any] = response.json()
        return payload

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def feature_flags_get() -> dict[str, Any]:
        """Every declared feature flag as resolved at engine start, with defaults and overrides."""
        return _call("GET", FLAGS_PATH)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True))
    def feature_flag_set(flag_id: str, value: bool | None) -> dict[str, Any]:
        """Set one per-machine feature flag override (true/false), or null to go back to the default.

        Takes effect at the NEXT engine start (answer carries applies=next_start).
        Refused for an undeclared id or on a store build profile.
        """
        return _call("PUT", f"{FLAGS_PATH}/{flag_id}", {"value": value})


__all__ = ["register_feature_flag_tools"]
