"""MCP track-edit tools (LIBUX-56): the agent twin of the library's Comment cell editor.

Split out of :mod:`apps.opendj_cli.mcp_server` (600-line ceiling). The tool
calls :func:`apps.opendj_cli.track_comment.set_track_comment`, the same code
``opendj track comment`` runs, so the MCP, CLI and UI paths store the comment
through one route (``PATCH /api/v1/tracks/{id}`` under ``If-Match``).

``track_handoff_apps`` and ``track_open_in`` (issue #15275) are
the twins of the track page's hand-off buttons: ``GET /api/v1/handoff/apps`` and
``POST /api/v1/tracks/{id}:open-in?app=rekordbox|djay``.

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
from apps.opendj_cli.track_comment import TrackCommentError, engine_client, set_track_comment

_MUTATING = ToolAnnotations(read_only_hint=False, destructive_hint=False)
_READ_ONLY = ToolAnnotations(read_only_hint=True)


def register_track_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    """Register the ``track_*`` edit tools on ``server``."""

    @server.tool(annotations=_MUTATING)
    def track_set_comment(stable_id: str, comment: str) -> dict[str, Any]:
        """Set one library track's comment, as the Comment cell editor does; an empty string clears it.

        Stored as the user's own comment, which the library shows in place of
        the rekordbox comment. Returns the stored value and the track's new ETag.
        """
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            with engine_client(origin.base_url) as client:
                return set_track_comment(client, stable_id, comment)
        except TrackCommentError as error:
            raise tool_error(error.to_dict()) from error
        except httpx.TransportError as error:
            raise tool_error(
                {"error": "engine_unreachable", "message": str(error), "origin": origin.base_url}
            ) from error

    @server.tool(annotations=_READ_ONLY)
    def track_handoff_apps() -> dict[str, Any]:
        """Which hand-off apps (rekordbox, djay) this machine can open a track in, and why not when absent."""
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            with engine_client(origin.base_url) as client:
                response = client.get("/api/v1/handoff/apps")
        except httpx.TransportError as error:
            raise tool_error(
                {"error": "engine_unreachable", "message": str(error), "origin": origin.base_url}
            ) from error
        if not response.is_success:
            raise tool_error({"error": "handoff_apps_failed", "status_code": response.status_code, "detail": response.text})
        return {"apps": response.json()["apps"]}

    @server.tool(annotations=_MUTATING)
    def track_open_in(stable_id: str, app: Literal["rekordbox", "djay"]) -> dict[str, Any]:
        """Open a library track's local file in rekordbox or djay Pro, as the track page's hand-off button does."""
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        path = f"/api/v1/tracks/{urllib.parse.quote(stable_id, safe='')}:open-in"
        try:
            with engine_client(origin.base_url) as client:
                response = client.post(path, params={"app": app})
        except httpx.TransportError as error:
            raise tool_error(
                {"error": "engine_unreachable", "message": str(error), "origin": origin.base_url}
            ) from error
        if not response.is_success:
            try:
                detail = response.json().get("detail")
            except (ValueError, AttributeError):
                detail = response.text
            refusal = detail if isinstance(detail, dict) else {"message": detail}
            raise tool_error(
                {
                    "error": "open_in_refused",
                    "status_code": response.status_code,
                    "code": refusal.get("code"),
                    "message": refusal.get("message"),
                }
            )
        return {"opened": True, "app": app, "stable_id": stable_id}
