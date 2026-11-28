"""MCP preview, apply and score adapters for the existing PLAY IT routes (#15710)."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin

TIMEOUT_S = 30.0
_REORDERS = ToolAnnotations(read_only_hint=False, destructive_hint=False)
_READ_ONLY = ToolAnnotations(read_only_hint=True)


def _membership_order(order: list[str], detail: dict[str, Any]) -> list[str]:
    """Translate track occurrences to distinct memberships without changing their identity."""
    tracks = detail.get("tracks")
    if not isinstance(tracks, list) or len(tracks) != len(order):
        raise ValueError("Playlist tracks must contain every proposed membership exactly once")
    memberships: dict[str, deque[str]] = defaultdict(deque)
    seen: set[str] = set()
    for track in tracks:
        if not isinstance(track, dict):
            raise TypeError("Playlist tracks must be membership objects")
        stable_id, item_id = track.get("stable_id"), track.get("item_id")
        if not isinstance(stable_id, str) or not stable_id:
            raise ValueError("Every playlist membership must have a non-empty stable_id")
        if not isinstance(item_id, str) or not item_id or item_id in seen:
            raise ValueError("Every playlist membership must have a distinct non-empty item_id")
        seen.add(item_id)
        memberships[stable_id].append(item_id)
    item_ids = []
    for stable_id in order:
        if not memberships[stable_id]:
            raise ValueError(f"Proposed track {stable_id!r} has no remaining playlist membership")
        item_ids.append(memberships[stable_id].popleft())
    return item_ids


def _response_document(response: httpx.Response, tool_error: Callable[[dict[str, Any]], ToolError]) -> dict[str, Any]:
    """Keep route refusal reasons intact and reject malformed success documents."""
    try:
        answered = response.json()
    except ValueError:
        answered = response.text
    if not response.is_success:
        reason = answered
        if isinstance(answered, dict):
            reason = answered.get("message") or answered.get("detail") or answered.get("title") or answered
        raise tool_error(
            {
                "error": "play_it_refused",
                "status_code": response.status_code,
                "message": reason,
                "detail": answered,
            }
        )
    if not isinstance(answered, dict):
        raise tool_error({"error": "invalid_play_it_response", "message": "Expected a JSON response object"})
    return answered


def register_play_it_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    """Register PLAY IT tools using the shared engine origin and error contracts."""

    def _origin() -> str:
        try:
            return resolve_origin(lock_path()).base_url
        except EngineNotRunning as error:
            raise engine_not_running(error) from error

    def _invalid_response(message: str) -> ToolError:
        return tool_error({"error": "invalid_play_it_response", "message": message})

    def _request(client: httpx.Client, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = client.request(method, url, **kwargs)
        except httpx.TransportError as error:
            raise tool_error({"error": "engine_unreachable", "message": str(error)}) from error
        return _response_document(response, tool_error)

    @server.tool(annotations=_REORDERS)
    def order_playlist(playlist_id: str, dry_run: bool = True) -> dict[str, Any]:
        """Preview PLAY IT by default; apply with dry_run=False. Stale solves fail without retry."""
        origin = _origin()
        encoded_id = quote(playlist_id, safe="")
        with httpx.Client(timeout=TIMEOUT_S) as client:
            solve = _request(client, "POST", f"{origin}/api/v1/play-it/{encoded_id}/solve", json={})
            if dry_run:
                return solve
            etag, order = solve.get("etag"), solve.get("proposed_order")
            if not isinstance(etag, str) or not etag:
                raise _invalid_response("Solve must provide a non-empty etag before applying")
            if not isinstance(order, list) or any(not isinstance(sid, str) or not sid for sid in order):
                raise _invalid_response("Solve must provide proposed_order as a list of non-empty stable IDs")
            playlist_url = f"{origin}/api/v1/playlists/{encoded_id}"
            detail = _request(client, "GET", playlist_url)
            try:
                item_ids = _membership_order(order, detail)
            except (TypeError, ValueError) as error:
                raise _invalid_response(str(error)) from error
            _request(
                client,
                "POST",
                f"{playlist_url}/items:save-order",
                json={"item_ids": item_ids},
                headers={"If-Match": etag},
            )
            return solve

    @server.tool(annotations=_READ_ONLY)
    def score_order(playlist_id: str, order: list[str]) -> dict[str, Any]:
        """Score an order of track stable IDs through PLAY IT, without solving or writing."""
        url = f"{_origin()}/api/v1/play-it/{quote(playlist_id, safe='')}/score"
        with httpx.Client(timeout=TIMEOUT_S) as client:
            return _request(client, "POST", url, json={"order": order})


__all__ = ["register_play_it_tools"]
