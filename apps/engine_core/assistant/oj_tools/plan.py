"""``plan_write`` and ``plan_read``: OJ keeps a checklist for the task in hand (``plan.py``).

Read-gated: they change only OJ's own plan. A step's ``command`` runs later,
through the duty, under the same approval ticks as any action.
"""

from __future__ import annotations

from typing import Any

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec
from apps.engine_core.assistant.core_tools import engine_json

PLAN_PATH: str = "/api/v1/assistant/plan"


async def _plan_write(ctx: ToolContext, args: dict[str, Any]) -> Any:
    steps = args.get("steps")
    if not isinstance(steps, list):
        raise ToolFailure("invalid_arguments", "steps must be a list")
    return await engine_json(ctx, "PUT", PLAN_PATH, {"title": args.get("title"), "steps": steps})


async def _plan_read(ctx: ToolContext, _args: dict[str, Any]) -> Any:
    return await engine_json(ctx, "GET", PLAN_PATH)


_STEP = {
    "type": "object",
    "properties": {
        "id": {"type": "integer", "description": "Keep a step's id when you update it; omit for a new step."},
        "text": {"type": "string", "description": "What the step does, in plain words."},
        "state": {"type": "string", "enum": ["pending", "in_progress", "done", "skipped", "failed"]},
        "command": {
            "type": "string",
            "description": "Optional: one opendj verb line the duty runs when the step falls due, "
            "e.g. 'stem_mute 2 vocal true'.",
        },
        "due": {
            "type": "object",
            "description": "Optional: when to run command: {track: stable_id, at_ms: position} or {at: ISO UTC}.",
        },
    },
    "required": ["text"],
}

TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="plan_write",
        description=(
            "Keep a plan for a task of several steps (such as swapping vocals on each track of a set): send the "
            "whole list each time, keep step ids, one step in_progress at a time, and update it as steps happen; "
            "he sees it as a checklist. A step with a command and a due point is run by the duty when it falls due "
            "(only while a set duty is live) and ticked off. CLI: opendj oj plan; MCP: assistant_plan."
        ),
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "The task, in a few words."},
                "steps": {"type": "array", "items": _STEP},
            },
            "required": ["steps"],
        },
        gate="read",
        run=_plan_write,
    ),
    ToolSpec(
        name="plan_read",
        description="Read your plan with each step's state and what happened. Reads only. CLI: opendj oj plan.",
        parameters={"type": "object", "properties": {}, "required": []},
        gate="read",
        run=_plan_read,
    ),
)
