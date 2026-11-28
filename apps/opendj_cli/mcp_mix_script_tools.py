"""MCP tools ``mix_script_run``, ``mix_script_stop``, ``mix_script_status`` (MIXSCRIPT-16451).

The same requests and status document as ``opendj mix-script run|stop|status``
(``apps/opendj_cli/mix_script_cli.py``); a refusal (422 bad script, 409 no
performance page) is a tool error carrying the server's detail.

-Claude
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.mix_script_cli import MixScriptRefused, call_mix_script
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin


def register_mix_script_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    def _call(action: str, text: str | None = None) -> dict[str, Any]:
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            with httpx.Client() as client:
                return call_mix_script(origin.base_url, action, client=client, text=text)
        except MixScriptRefused as error:
            raise tool_error(
                {"error": error.code, "message": error.message, "status_code": error.status_code}
            ) from error
        except httpx.TransportError as error:
            raise tool_error({"error": "engine_unreachable", "message": str(error)}) from error

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def mix_script_run(text: str) -> dict[str, Any]:
        """Start a scripted mix loop from mix script ``text``; a run already going is replaced.

        A script that does not parse is refused with the line it failed on.
        Needs the performance page open. Returns the run's status document.
        """
        return _call("run", text)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def mix_script_stop() -> dict[str, Any]:
        """Stop the scripted mix loop (safe when none is running). Returns the status document."""
        return _call("stop")

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def mix_script_status() -> dict[str, Any]:
        """The scripted mix loop's status: running, name, pass, beat, commands_sent, last_error."""
        return _call("status")


__all__ = ["register_mix_script_tools"]
