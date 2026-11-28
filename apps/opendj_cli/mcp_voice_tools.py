"""MCP voice probe tool (issue #15667): test what a typed voice command would do.

The agent twin of the typed command entry: one ``POST /api/v1/voice/probe``
on the running engine with ``{text}``. The answer is the grammar's verdict
(``intent``, ``slots``, ``blocked``, ``reason``, ``reply``) and is
``probe_only``: nothing runs on the decks. A grammar miss or a blocked
SAVE_CUE or RATE_TRACK is returned as is, so the agent reads why nothing would
run; only a refused or unreachable engine is a tool error.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli.mcp_safety import engine_error_code
from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin

_PROBE = ToolAnnotations(read_only_hint=False, destructive_hint=False)
VOICE_PROBE_PATH = "/api/v1/voice/probe"
TIMEOUT_S = 10.0


def register_voice_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    """Register ``voice_probe`` on ``server``."""

    @server.tool(annotations=_PROBE)
    def voice_probe(text: str) -> dict[str, Any]:
        """What the typed voice command ``text`` would do: intent, slots and whether it is blocked.

        ``intent: null`` with ``reason: grammar_miss`` means the grammar did not
        understand the phrase; ``blocked: true`` marks a destructive intent the
        probe refuses to run. Nothing is played or changed.
        """
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            with httpx.Client(timeout=TIMEOUT_S) as client:
                response = client.post(f"{origin.base_url}{VOICE_PROBE_PATH}", json={"text": text})
        except httpx.TransportError as error:
            raise tool_error(
                {"error": "engine_unreachable", "message": str(error), "origin": origin.base_url}
            ) from error
        try:
            body: Any = response.json()
        except ValueError:
            raise tool_error(
                {"error": "engine_bad_response", "status_code": response.status_code, "text": response.text[:500]}
            ) from None
        if not response.is_success:
            detail = body.get("detail") if isinstance(body, dict) else None
            raise tool_error(
                {
                    "error": engine_error_code(detail, response.status_code),
                    "status_code": response.status_code,
                    "detail": detail or body,
                }
            )
        return body
