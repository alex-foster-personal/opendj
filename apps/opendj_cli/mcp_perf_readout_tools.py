"""MCP tool ``perf_readouts``: the top-bar performance card rows (PERFREADOUT-12579).

Same read as ``opendj perf_readouts`` (:func:`read_perf_readouts`), so both
return the same serialized rows. Read-only: no tool writes the telemetry sink.

``order_timings`` (issue #15326) reads ``GET /api/v1/commands/timings``
(AGENT-10047): count, p50 and p95 in ms of the last answered orders, overall
and by type, returned as the engine answers it (no orders yet: count 0 and
null percentiles).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin
from apps.opendj_cli.perf_readouts_cli import PerfReadoutsUnavailable, read_perf_readouts

ORDER_TIMINGS_PATH = "/api/v1/commands/timings"
ORDER_TIMINGS_TIMEOUT_S = 10.0


def register_perf_readout_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    """Register the read-only ``perf_readouts`` and ``order_timings`` tools."""

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def perf_readouts() -> dict[str, Any]:
        """Top-bar performance card rows (key, name, value, explainer, detail) from the last page sample."""
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            return read_perf_readouts(origin.base_url)
        except PerfReadoutsUnavailable as error:
            code = "no_readouts" if error.status_code == 404 else "engine_error"
            raise tool_error({"error": code, "status_code": error.status_code, "detail": error.detail}) from error
        except httpx.HTTPError as error:
            raise tool_error({"error": "engine_unreachable", "message": str(error)}) from error

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def order_timings() -> dict[str, Any]:
        """Order round trips: count, p50 and p95 (ms) of the last answered orders, overall and by command type."""
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            response = httpx.get(f"{origin.base_url}{ORDER_TIMINGS_PATH}", timeout=ORDER_TIMINGS_TIMEOUT_S)
        except httpx.HTTPError as error:
            raise tool_error({"error": "engine_unreachable", "message": str(error)}) from error
        if not response.is_success:
            raise tool_error(
                {"error": "engine_error", "status_code": response.status_code, "detail": response.text[:500]}
            )
        body: dict[str, Any] = response.json()
        return body


__all__ = ["register_perf_readout_tools"]
