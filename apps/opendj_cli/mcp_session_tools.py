"""MCP session tools (SESSION-PLAYED-01): read, resume or reset the session played set.

Same documents as ``opendj --json session played|resume|new``. ``rescue_snapshots``
reads the crash rescue ring (``GET /api/v1/rescue/snapshots``); it never restores.
``preflight`` reads the boot gate (``GET /api/v1/preflight``, issue #15876); a failed
gate is a result, not a tool error.

-Claude
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin
from apps.opendj_cli.session_cli import REQUEST_TIMEOUT_S, SessionRequestFailed, request_session

_READ_ONLY = ToolAnnotations(read_only_hint=True)
_MUTATING = ToolAnnotations(read_only_hint=False, destructive_hint=False)
# Clears the live set; the old session is archived on disk, not deleted.
_RESETS = ToolAnnotations(read_only_hint=False, destructive_hint=True)
RESCUE_SNAPSHOTS_PATH = "/api/v1/rescue/snapshots"
PREFLIGHT_PATH = "/api/v1/preflight"
#: The boot gate samples library files for audio access before it answers.
PREFLIGHT_TIMEOUT_S = 30.0


def _get_json(base_url: str, path: str, timeout_s: float = REQUEST_TIMEOUT_S) -> dict[str, Any]:
    """GET ``path`` on a running engine; raises on any non-2xx, as ``request_session`` does."""
    with httpx.Client(timeout=timeout_s) as client:
        response = client.get(f"{base_url.rstrip('/')}{path}")
    if not response.is_success:
        raise SessionRequestFailed(response.status_code, response.text)
    return response.json()


def register_session_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    def _call(verb: str) -> dict[str, Any]:
        return _engine(lambda base_url: request_session(base_url, verb))

    def _engine(fetch: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            return fetch(origin.base_url)
        except SessionRequestFailed as error:
            raise tool_error(
                {"error": "request_failed", "status_code": error.status_code, "detail": error.detail}
            ) from error
        except httpx.TransportError as error:
            raise tool_error(
                {"error": "engine_unreachable", "message": str(error), "origin": origin.base_url}
            ) from error

    @server.tool(annotations=_READ_ONLY)
    def session_played() -> dict[str, Any]:
        """Tracks this DJ session already played (the green library rows). Returns
        ``{session_id, started_at_ms, last_activity_ms, idle_ms, expired, expiry_ms, count,
        played_ids, played: [{stable_id, at_ms}]}``. ``expired`` is true after 12 h idle;
        the ids are kept until ``session_resume`` or ``session_new``."""
        return _call("played")

    @server.tool(annotations=_MUTATING)
    def session_resume() -> dict[str, Any]:
        """Continue the stored session (clears ``expired``), keeping every played id."""
        return _call("resume")

    @server.tool(annotations=_RESETS)
    def session_new() -> dict[str, Any]:
        """Start a new session with an empty played set. The old session is archived on disk."""
        return _call("new")

    @server.tool(annotations=_READ_ONLY)
    def rescue_snapshots() -> dict[str, Any]:
        """The crash rescue snapshot ring: each snapshot's metadata and
        its age, so you can see what a restore would bring back before proposing one.
        Read-only; restoring is the user's action in the app."""
        return _engine(lambda base_url: _get_json(base_url, RESCUE_SNAPSHOTS_PATH))

    @server.tool(annotations=_READ_ONLY)
    def preflight() -> dict[str, Any]:
        """The boot gate the app shows at start: ``{status: pass|fail, advisories, checks: [{id, label,
        status, severity, detail, remediation}]}``. A failed gate is returned as a result, with each
        failed row's remediation. Read-only; re-checking is calling it again."""
        return _engine(lambda base_url: _get_json(base_url, PREFLIGHT_PATH, PREFLIGHT_TIMEOUT_S))
