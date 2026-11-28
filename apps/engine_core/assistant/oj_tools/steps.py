"""``steps_raise``: OJ lifts its own step cap for a big task (OJ-16244).

A reply may take ``MAX_TOOL_ROUNDS`` steps (model round trips). For a big
task, such as owning a set, OJ raises the cap for the rest of the
conversation, up to ``STEP_CAP_CEILING``. The agent loop answers this call
itself (``agent._Loop.raise_steps``) because the cap is the loop's own state;
this module only registers the tool so the model is offered it.
"""

from __future__ import annotations

from typing import Any

from apps.engine_core.assistant.agent_contract import (
    MAX_TOOL_ROUNDS,
    STEP_CAP_CEILING,
    STEPS_TOOL,
    ToolContext,
    ToolFailure,
    ToolSpec,
)


async def _answered_by_the_loop(_ctx: ToolContext, _args: dict[str, Any]) -> Any:
    raise ToolFailure("invalid_arguments", f"{STEPS_TOOL} is answered by the agent loop, not run as a tool")


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name=STEPS_TOOL,
        description=(
            f"Raise how many steps you may take in one reply, for the rest of this conversation, when you take on a "
            f"big task such as owning a set (the cap is {MAX_TOOL_ROUNDS}, at most {STEP_CAP_CEILING}). Say in one "
            "short line that you raised it. Reads nothing and changes nothing in the app. "
            "CLI and MCP: none (it is this reply's own budget); see GET /api/v1/assistant/status step_cap."
        ),
        parameters={
            "type": "object",
            "properties": {
                "steps": {"type": "integer", "minimum": 1, "maximum": STEP_CAP_CEILING, "description": "New cap."}
            },
            "required": ["steps"],
        },
        gate="read",
        run=_answered_by_the_loop,
    ),
)
