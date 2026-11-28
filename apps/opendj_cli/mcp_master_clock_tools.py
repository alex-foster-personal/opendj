"""MCP ``master_clock``: the next master beat, bar and phrase start (agent parity for the click track).

One GET to the running engine's ``/api/v1/master-clock``, so MCP returns the same document as
REST and ``opendj api GET /api/v1/master-clock``. A non-2xx answer is a tool error with the
engine's code; no engine is ``engine_not_running``. ``available: false`` with a reason is an
answer, not an error: there is no master, no trusted grid, or no live page.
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
MASTER_CLOCK_PATH = "/api/v1/master-clock"
TIMEOUT_S = 10.0


def register_master_clock_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    """Register the read-only ``master_clock`` tool on ``server``."""

    @server.tool(annotations=_READ_ONLY)
    def master_clock() -> dict[str, Any]:
        """Where the next MASTER beat, bar and phrase start fall, in beats and ms from now.

        The same grid the waveform click track draws: phrases are 4 bars of 4 beats from the
        master's latest analysed phrase start. ``available`` false carries ``reason`` and
        ``reason_text`` (no master, no trusted beatgrid, no live page).
        """
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            with httpx.Client(timeout=TIMEOUT_S) as client:
                response = client.get(f"{origin.base_url}{MASTER_CLOCK_PATH}")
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
        if not isinstance(body, dict):
            raise tool_error(
                {"error": "engine_bad_response", "status_code": response.status_code, "text": response.text[:500]}
            )
        return body


__all__ = ["register_master_clock_tools"]
