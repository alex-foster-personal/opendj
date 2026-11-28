"""MCP tool ``assistant_approval_modes`` (OJ approval modes).

The same ``/api/v1/assistant/approval-modes`` route as the OJ panel's Approvals
button and ``opendj oj approvals``. A non-2xx answer is a tool error carrying the
engine's detail, never an empty result.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlencode

import httpx

from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.oj_cli import (
    APPROVALS_PATH,
    CONVERSATION_PATH,
    DUTIES_PATH,
    FEEDBACK_PATH,
    MEMORY_PATH,
    MODEL_PATH,
    PLAN_PATH,
    SKILLS_PATH,
)
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin

_TIMEOUT_S = 30.0


def register_oj_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
) -> None:
    def _call(method: str, body: dict[str, Any] | None = None, path: str = APPROVALS_PATH) -> dict[str, Any]:
        try:
            origin = resolve_origin(lock_path())
        except EngineNotRunning as error:
            raise engine_not_running(error) from error
        try:
            response = httpx.request(method, f"{origin.base_url}{path}", json=body, timeout=_TIMEOUT_S)
        except httpx.TransportError as error:
            raise tool_error({"error": "engine_unreachable", "message": str(error)}) from error
        if not response.is_success:
            raise tool_error(
                {"error": "engine_error", "status_code": response.status_code, "body": response.text[:500]}
            )
        answer: dict[str, Any] = response.json()
        return answer

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True))
    def assistant_approval_modes(preapproved: list[str] | Literal["all"] | None = None) -> dict[str, Any]:
        """Which kinds of OJ action run without asking on this machine (the OJ panel's Approvals button).

        No argument reads them. preapproved replaces the ticked groups: any of playback, decks,
        transitions, library, view, duplicates, relocate, stems, usb; [] asks for everything;
        "all" ticks every group, including groups a later update adds. Deleting tracks always
        asks and is listed under always_asks.
        """
        return _call("GET") if preapproved is None else _call("PUT", {"preapproved": preapproved})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True))
    def assistant_model(model: str | None = None) -> dict[str, Any]:
        """Which model OJ calls on this machine, the short list of choices, and any env override.

        No argument reads it. model sets one of the listed ids for the next message.
        """
        return _call("GET", path=MODEL_PATH) if model is None else _call("PUT", {"model": model}, path=MODEL_PATH)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False))
    def assistant_feedback(
        since: str | None = None,
        state: str | None = None,
        entry_id: int | None = None,
        new_state: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """OJ's feedback log: what the owner asked OJ for, in his words, and how far each got.

        No argument lists everything; since (ISO UTC) and state (new, filed, built, in_app, declined) filter.
        entry_id with new_state moves one entry along, with an optional note such as a PR link.
        Same route as opendj oj feedback.
        """
        if entry_id is not None:
            if new_state is None:
                raise tool_error({"error": "invalid_arguments", "message": "entry_id needs new_state"})
            return _call("PATCH", {"state": new_state, "note": note}, path=f"{FEEDBACK_PATH}/{entry_id}")
        query = urlencode({k: v for k, v in (("since", since), ("state", state)) if v is not None})
        return _call("GET", path=f"{FEEDBACK_PATH}?{query}" if query else FEEDBACK_PATH)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False))
    def assistant_memory(add: str | None = None, forget: int | None = None) -> dict[str, Any]:
        """OJ's memory notes on this computer, which it reads at the start of every chat.

        No argument lists them; add stores one note; forget removes one by id. Same route as opendj oj memory.
        """
        if add is not None:
            return _call("POST", {"text": add}, path=MEMORY_PATH)
        if forget is not None:
            return _call("DELETE", path=f"{MEMORY_PATH}/{forget}")
        return _call("GET", path=MEMORY_PATH)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False))
    def assistant_skills(
        name: str | None = None,
        description: str | None = None,
        body: str | None = None,
        delete: bool = False,
        rename_to: str | None = None,
        restore_version: int | None = None,
    ) -> Any:
        """OJ's skills: short procedures OJ follows, with links, lint and history (same routes as the skill editor).

        No argument lists them. name alone shows one; with description and body it saves (create or update);
        delete=true moves it to trash (for a copy of a built-in, resets it); rename_to renames it and rewrites
        links; restore_version saves an earlier version again (0 undoes a delete). Same route as opendj oj skills.
        """
        if name is None:
            return _call("GET", path=SKILLS_PATH)
        one = f"{SKILLS_PATH}/{name}"
        if description is not None and body is not None:
            return _call("PUT", {"description": description, "body": body}, path=one)
        if delete:
            return _call("DELETE", path=one)
        if rename_to is not None:
            return _call("POST", {"to": rename_to}, path=f"{one}/rename")
        if restore_version is not None:
            return _call("POST", {"version": restore_version or None}, path=f"{one}/restore")
        return _call("GET", path=one)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True))
    def assistant_duties(duty_id: str | None = None, cancel: bool = False) -> dict[str, Any]:
        """What OJ is keeping watch on, such as a set it runs (the OJ panel's watching line).

        No argument lists every duty. duty_id reads one with its recent events; with cancel=true it
        stops that duty (the music keeps playing). Same route as opendj oj duties.
        """
        if duty_id is None:
            if cancel:
                raise tool_error({"error": "invalid_arguments", "message": "cancel needs a duty_id"})
            return _call("GET", path=DUTIES_PATH)
        if cancel:
            return _call("POST", {"reason": "an agent stopped it"}, path=f"{DUTIES_PATH}/{duty_id}/cancel")
        return _call("GET", path=f"{DUTIES_PATH}/{duty_id}")

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True))
    def assistant_plan(clear: bool = False) -> dict[str, Any]:
        """The plan OJ keeps for the task in hand (the OJ panel's checklist): title, steps, each step's state.

        clear=true empties it. Same route as opendj oj plan.
        """
        return _call("DELETE", path=PLAN_PATH) if clear else _call("GET", path=PLAN_PATH)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False))
    def assistant_conversation(new: bool = False) -> dict[str, Any]:
        """The whole OJ chat as the engine kept it, unclipped: what started each request, then each event.

        new=true starts a new chat (the old one is archived). Same route as opendj oj conversation.
        """
        return _call("DELETE", path=CONVERSATION_PATH) if new else _call("GET", path=CONVERSATION_PATH)


__all__ = ["register_oj_tools"]
