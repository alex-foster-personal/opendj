"""MCP playlist folder tools (issue #15607): New folder, New sub-list and Move list by name.

``playlist_new`` makes a folder, a playlist or a sub-list in one
``POST /api/v1/playlists`` call carrying ``parent_id`` and ``kind``.
``playlist_move`` puts a list under a folder (or at the root when
``parent_id`` is None) with one ``PUT /api/v1/playlists/{id}/organization``,
the same route the sidebar uses. Both send ``X-Undo-Session``, which the
organization route requires. A non-2xx answer is a tool error.

-Claude
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import httpx

from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin

_ORGANIZES = ToolAnnotations(read_only_hint=False, destructive_hint=False)
TIMEOUT_S = 30.0
UNDO_HEADERS = {"X-Undo-Session": "opendj-mcp"}

ListKind = Literal["folder", "playlist", "set"]


def register_playlist_folder_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    """Register ``playlist_new`` and ``playlist_move`` on ``server``."""

    def _send(method: str, path: str, body: dict[str, Any], refused: str) -> dict[str, Any]:
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            with httpx.Client(timeout=TIMEOUT_S) as client:
                response = client.request(method, f"{origin.base_url}{path}", json=body, headers=UNDO_HEADERS)
        except httpx.TransportError as error:
            raise tool_error({"error": "engine_unreachable", "message": str(error)}) from error
        try:
            answered = response.json()
        except ValueError:
            answered = response.text
        if not response.is_success:
            detail = answered.get("detail", answered) if isinstance(answered, dict) else answered
            raise tool_error({"error": refused, "status_code": response.status_code, "detail": detail})
        return answered

    @server.tool(annotations=_ORGANIZES)
    def playlist_new(name: str, parent_id: str | None = None, kind: ListKind = "playlist") -> dict[str, Any]:
        """Make a folder, playlist or sub-list (``parent_id`` = its folder) in one call. Undoable."""
        body = {"name": name, "parent_id": parent_id, "kind": kind}
        return _send("POST", "/api/v1/playlists", body, "playlist_new_refused")

    @server.tool(annotations=_ORGANIZES)
    def playlist_move(playlist_id: str, parent_id: str | None = None, sort_index: int | None = None) -> dict[str, Any]:
        """Move a list under folder ``parent_id`` (None = the root), at ``sort_index`` when given. Undoable."""
        body: dict[str, Any] = {"parent_id": parent_id}
        if sort_index is not None:
            body["sort_index"] = sort_index
        path = f"/api/v1/playlists/{urllib.parse.quote(playlist_id, safe='')}/organization"
        return _send("PUT", path, body, "playlist_move_refused")


__all__ = ["register_playlist_folder_tools"]
