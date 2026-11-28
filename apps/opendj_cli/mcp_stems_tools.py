"""MCP stem reads (issue #15294): ``stem_state`` and ``stem_cache_status``.

Read-only twins of what the deck's stem row and the stem cache panel show:
``GET /api/v1/tracks/{stable_id}/stems/state`` (local, cloud, fetching, error,
none; never starts a download) and ``GET /api/v1/stems/cache/status`` (healthy
or low_disk). A non-2xx answer is a tool error carrying the engine's detail,
never an empty result.

Issue #15666 adds the stems PRD's parity rows: read-only ``stem_plan``,
``stem_estimate`` and ``stem_live_capability``, and two writes that are not
annotated read-only, so a client asks first: ``stem_bulk_hydrate`` (POST
``/api/v1/stems/bulk-hydrate``) and ``stem_index_build`` (POST
``/api/v1/stems/index/build``).
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin

_READ_ONLY = ToolAnnotations(read_only_hint=True)
_WRITE = ToolAnnotations(read_only_hint=False)
_TIMEOUT_S = 15.0
#: Bulk hydrate downloads stem-sets and index build walks the journal before answering.
_WRITE_TIMEOUT_S = 600.0


def register_stems_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    """Register the stem reads and the two stem writes on ``server``."""

    def _request(method: str, path: str, *, params: dict[str, str] | None = None, body: Any = None) -> dict[str, Any]:
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        timeout = _TIMEOUT_S if method == "GET" else _WRITE_TIMEOUT_S
        try:
            response = httpx.request(method, f"{origin.base_url}{path}", params=params, json=body, timeout=timeout)
        except httpx.TransportError as error:
            raise tool_error({"error": "engine_unreachable", "message": str(error)}) from error
        if not response.is_success:
            raise tool_error(
                {"error": "engine_error", "status_code": response.status_code, "body": response.text[:500]}
            )
        answer: dict[str, Any] = response.json()
        return answer

    def _get(path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        return _request("GET", path, params=params)

    @server.tool(annotations=_READ_ONLY)
    def stem_state(stable_id: str) -> dict[str, Any]:
        """One track's stem state, as the deck's stem row shows it. Read-only: never starts a download."""
        return _get(f"/api/v1/tracks/{urllib.parse.quote(stable_id, safe='')}/stems/state")

    @server.tool(annotations=_READ_ONLY)
    def stem_cache_status() -> dict[str, Any]:
        """Where the stem cache stands against the free-disk floor (``healthy`` or ``low_disk``). Read-only."""
        return _get("/api/v1/stems/cache/status")

    @server.tool(annotations=_READ_ONLY)
    def stem_plan(tier: str | None = None) -> dict[str, Any]:
        """The separation plan for one tier (S, M, L or LOCAL; the engine's default when omitted). Read-only."""
        return _get("/api/v1/stems/plan", None if tier is None else {"tier": tier})

    @server.tool(annotations=_READ_ONLY)
    def stem_estimate(seconds: float, gpu: str | None = None) -> dict[str, Any]:
        """Every separation tier costed for one track of ``seconds``; unbenchmarked tiers say so. Read-only."""
        params = {"seconds": f"{seconds:g}"}
        if gpu is not None:
            params["gpu"] = gpu
        return _get("/api/v1/stems/estimate", params)

    @server.tool(annotations=_READ_ONLY)
    def stem_live_capability() -> dict[str, Any]:
        """Whether this machine can play live stems, and why not when it cannot. Read-only."""
        return _get("/api/v1/stems/live-capability")

    @server.tool(annotations=_WRITE)
    def stem_bulk_hydrate(
        budget_bytes: int,
        stable_ids: list[str] | None = None,
        playlist: str | None = None,
        include_reserved: bool = False,
    ) -> dict[str, Any]:
        """Download cloud stem-sets for ``stable_ids`` or one ``playlist`` up to ``budget_bytes``. Writes the stem cache."""
        body: dict[str, Any] = {}
        if stable_ids is not None:
            body["stable_ids"] = stable_ids
        if playlist is not None:
            body["playlist"] = playlist
        body["budget_bytes"] = budget_bytes
        body["include_reserved"] = include_reserved
        return _request("POST", "/api/v1/stems/bulk-hydrate", body=body)

    @server.tool(annotations=_WRITE)
    def stem_index_build(publish: bool = False) -> dict[str, Any]:
        """Build the stem index from the separation journal; ``publish`` also uploads it. Writes the index."""
        return _request("POST", "/api/v1/stems/index/build", body={"publish": publish})


__all__ = ["register_stems_tools"]
