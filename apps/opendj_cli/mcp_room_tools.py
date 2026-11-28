"""MCP tool ``room_state``: what the room hears, the same document as ``GET /api/v1/state/room``.

The OJ tool ``room_read`` and the CLI ``opendj room`` print the same fields:
audible (measured master output) with its reason, live decks, Auto DJ on and
next transition armed, and per deck duration, time left, ended and stems.

-Claude
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin

ROOM_PATH = "/api/v1/state/room"
_TIMEOUT_S = 10.0


def register_room_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def room_state() -> dict[str, Any]:
        """What the room hears now: audible and why, live decks, Auto DJ arming, per-deck time left and stems.

        Read this before saying music is playing. A deck whose ``ended`` is
        true has finished: playing it again restarts the track from 0.
        """
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            response = httpx.get(f"{origin.base_url}{ROOM_PATH}", timeout=_TIMEOUT_S)
        except httpx.TransportError as error:
            raise tool_error({"error": "engine_unreachable", "message": str(error)}) from error
        if response.status_code == 409:
            raise tool_error({"error": "no_performance_page", "message": "open the performance page first"})
        if not response.is_success:
            raise tool_error(
                {"error": "engine_error", "status_code": response.status_code, "body": response.text[:500]}
            )
        body: dict[str, Any] = response.json()
        return body


__all__ = ["register_room_tools"]
