"""MCP tools ``starter_pack_status`` and ``starter_pack_install`` (ONBOARD-17120).

Twins of ``opendj starter-pack`` and the onboarding button: GET
``/api/v1/setup/starter-pack`` and POST ``/api/v1/setup/starter-pack/install``
followed through ``/api/v1/jobs/<id>`` to a terminal status.

-Claude
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin
from apps.opendj_cli.starter_pack_cli import STATUS_PATH, follow_install

_TIMEOUT_S = 30.0


def register_starter_pack_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    def _base_url() -> str:
        try:
            return resolve_origin(lock_path()).base_url
        except EngineNotRunning as error:
            raise engine_not_running(error) from error

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def starter_pack_status() -> dict[str, Any]:
        """The free starter pack: tracks, licences, size, and whether it is installed (state offline when unreachable)."""
        try:
            response = httpx.get(f"{_base_url()}{STATUS_PATH}", timeout=_TIMEOUT_S)
            response.raise_for_status()
        except httpx.HTTPError as error:
            raise tool_error({"error": "engine_error", "message": str(error)}) from error
        payload: dict[str, Any] = response.json()
        return payload

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True))
    def starter_pack_install(wait: bool = True) -> dict[str, Any]:
        """Download, verify, import and playlist the free starter pack (the onboarding button). Idempotent.

        Returns the job row; with wait=true (default) only once it is succeeded, failed or cancelled.
        """
        try:
            return follow_install(_base_url(), wait=wait)
        except httpx.HTTPError as error:
            raise tool_error({"error": "engine_error", "message": str(error)}) from error


__all__ = ["register_starter_pack_tools"]
