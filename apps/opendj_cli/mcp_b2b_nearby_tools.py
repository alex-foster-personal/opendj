"""B2B Nearby MCP tools (B2BNEAR-05): the B2B partner tab's Nearby list, one tool per action.

No logic of their own: each tool calls a row of ``b2b_nearby_cli.NEARBY_ROUTES``, the same
HTTP route the panel and ``opendj b2b_nearby`` call. Accepting a request pairs this laptop,
so ``b2b_nearby_accept`` is the agent twin of a person pressing Accept, never automatic.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli.b2b_nearby_cli import NEARBY_ROUTES
from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin

#: tool name -> ``NEARBY_ROUTES`` action.
B2B_NEARBY_TOOLS: dict[str, str] = {
    "b2b_nearby_list": "list",
    "b2b_nearby_set_accepting": "accepting",
    "b2b_nearby_ask": "ask",
    "b2b_nearby_cancel_ask": "cancel",
    "b2b_nearby_requests": "requests",
    "b2b_nearby_accept": "accept",
    "b2b_nearby_decline": "decline",
    "b2b_nearby_reconnect": "reconnect",
}

_READ_ONLY = ToolAnnotations(read_only_hint=True)
_MUTATING = ToolAnnotations(read_only_hint=False)


def register_b2b_nearby_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    def http(tool: str, body: dict[str, Any] | None = None, arg: str = "") -> dict[str, Any]:
        method, path, _takes_arg, timeout_s = NEARBY_ROUTES[B2B_NEARBY_TOOLS[tool]]
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            response = httpx.request(method, f"{origin.base_url}{path.format(arg=arg)}", json=body, timeout=timeout_s)
        except httpx.HTTPError as error:
            raise tool_error({"error": "request_failed", "message": str(error)}) from error
        try:
            payload: Any = response.json()
        except ValueError:
            payload = {"raw": response.text[:500]}
        if not response.is_success:
            detail = payload.get("detail") if isinstance(payload, dict) else None
            code = detail.get("code") if isinstance(detail, dict) else None
            raise tool_error(
                {
                    "error": code or "upstream_error",
                    "status_code": response.status_code,
                    "route": f"{method} {path}",
                    "detail": detail if detail is not None else payload,
                }
            )
        return payload if isinstance(payload, dict) else {"body": payload}

    _register_listing_tools(server, http)
    _register_answer_tools(server, http)


_Http = Callable[..., dict[str, Any]]


def _register_listing_tools(server: MCPServer, http: _Http) -> None:
    @server.tool(annotations=_READ_ONLY)
    def b2b_nearby_list() -> dict[str, Any]:
        """Open DJs on this network (name, accepting, remembered partner, path), this laptop as listed, and
        the request this laptop is making. Waits for a fresh Bonjour scan (about 3 s)."""
        return http("b2b_nearby_list")

    @server.tool(annotations=_MUTATING)
    def b2b_nearby_set_accepting(accepting: bool) -> dict[str, Any]:
        """Let nearby Open DJs ask to B2B with this laptop (persisted). Off refuses and drops waiting requests."""
        return http("b2b_nearby_set_accepting", {"accepting": accepting})

    @server.tool(annotations=_MUTATING)
    def b2b_nearby_ask(id: str) -> dict[str, Any]:
        """Ask the nearby Open DJ ``id`` (from b2b_nearby_list) to B2B. Its DJ sees Accept / Decline for 60 s;
        poll b2b_nearby_list for ``outgoing.state`` (accepted, declined, expired)."""
        return http("b2b_nearby_ask", {"id": id})

    @server.tool(annotations=_MUTATING)
    def b2b_nearby_cancel_ask() -> dict[str, Any]:
        """Cancel this laptop's pending Ask to B2B."""
        return http("b2b_nearby_cancel_ask")


def _register_answer_tools(server: MCPServer, http: _Http) -> None:
    @server.tool(annotations=_READ_ONLY)
    def b2b_nearby_requests() -> dict[str, Any]:
        """B2B requests waiting here for Accept / Decline: who asks, and seconds left before each expires."""
        return http("b2b_nearby_requests")

    @server.tool(annotations=_MUTATING)
    def b2b_nearby_accept(request_id: str) -> dict[str, Any]:
        """Accept a waiting B2B request: pairs both laptops (replacing any current pairing). Answers pairing status."""
        return http("b2b_nearby_accept", arg=request_id)

    @server.tool(annotations=_MUTATING)
    def b2b_nearby_decline(request_id: str) -> dict[str, Any]:
        """Decline a waiting B2B request; the asker sees only "declined"."""
        return http("b2b_nearby_decline", arg=request_id)

    @server.tool(annotations=_MUTATING)
    def b2b_nearby_reconnect(id: str) -> dict[str, Any]:
        """Reconnect the remembered partner listed nearby as ``id``: no code, no prompt on its side;
        refused ``not_remembered`` if either laptop forgot the pairing."""
        return http("b2b_nearby_reconnect", {"id": id})
