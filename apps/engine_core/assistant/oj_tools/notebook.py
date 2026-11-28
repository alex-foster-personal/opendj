"""OJ's notebook tools: ``feedback_log``, ``feedback_list``, ``memory_add``, ``memory_list``, ``memory_forget``.

They write only OJ's own notebook in the engine's data dir (never the library
or the decks), so they are ``read``-gated: logging his words or a note never
waits for approval. Routes: ``notebook_api.py``.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from apps.engine_core.assistant.agent_contract import ToolContext, ToolSpec
from apps.engine_core.assistant.core_tools import engine_json
from apps.engine_core.assistant.notebook import FEEDBACK_KINDS, FEEDBACK_STATES
from apps.engine_core.assistant.oj_tools._args import required_int_arg, text_arg

FEEDBACK_PATH: str = "/api/v1/assistant/feedback"
MEMORY_PATH: str = "/api/v1/assistant/memory"
MAX_ID: int = 10**9


async def _feedback_log(ctx: ToolContext, args: dict[str, Any]) -> Any:
    body = {
        "words": text_arg(args, "words", required=True),
        "context": text_arg(args, "context"),
        "kind": text_arg(args, "kind") or "feature",
    }
    return await engine_json(ctx, "POST", FEEDBACK_PATH, body)


async def _feedback_list(ctx: ToolContext, args: dict[str, Any]) -> Any:
    query = {key: text_arg(args, key) for key in ("since", "state")}
    given = {key: value for key, value in query.items() if value is not None}
    return await engine_json(ctx, "GET", f"{FEEDBACK_PATH}?{urlencode(given)}" if given else FEEDBACK_PATH)


async def _memory_add(ctx: ToolContext, args: dict[str, Any]) -> Any:
    return await engine_json(ctx, "POST", MEMORY_PATH, {"text": text_arg(args, "text", required=True)})


async def _memory_list(ctx: ToolContext, _args: dict[str, Any]) -> Any:
    return await engine_json(ctx, "GET", MEMORY_PATH)


async def _memory_forget(ctx: ToolContext, args: dict[str, Any]) -> Any:
    note_id = required_int_arg(args, "note_id", low=1, high=MAX_ID)
    return await engine_json(ctx, "DELETE", f"{MEMORY_PATH}/{note_id}")


def _spec(name: str, description: str, properties: dict[str, Any], required: list[str], run: Any) -> ToolSpec:
    return ToolSpec(
        name=name,
        description=description,
        parameters={"type": "object", "properties": properties, "required": required},
        gate="read",
        run=run,
    )


TOOLS: tuple[ToolSpec, ...] = (
    _spec(
        "feedback_log",
        "Log a feature request, complaint or bug he voices about Open DJ or about you, in his exact words, so the "
        "team builds it; then say in one short line that it is logged and the team picks these up. Never debate it. "
        "Writes only your notebook. CLI: opendj oj feedback; MCP: assistant_feedback.",
        {
            "words": {"type": "string", "description": "His exact words, verbatim."},
            "context": {"type": "string", "description": "What you were doing when he said it, in one line."},
            "kind": {"type": "string", "enum": list(FEEDBACK_KINDS)},
        },
        ["words"],
        _feedback_log,
    ),
    _spec(
        "feedback_list",
        "Read the feedback log: what he asked for and how far each got (new, filed, built, in his app, declined). "
        "Reads only. CLI: opendj oj feedback; MCP: assistant_feedback.",
        {
            "since": {"type": "string", "description": "ISO UTC time; only entries logged or moved since then."},
            "state": {"type": "string", "enum": list(FEEDBACK_STATES)},
        },
        [],
        _feedback_list,
    ),
    _spec(
        "memory_add",
        "Remember one short note about him on this computer (a preference, how he likes sets built) when he tells "
        "you something to keep or asks you to remember it. You read these notes at the start of every chat. Say "
        "you will remember only after this returns. CLI: opendj oj memory add; MCP: assistant_memory.",
        {"text": {"type": "string", "description": "The note, one or two plain sentences."}},
        ["text"],
        _memory_add,
    ),
    _spec(
        "memory_list",
        "Read your memory notes with their ids. Reads only. CLI: opendj oj memory; MCP: assistant_memory.",
        {},
        [],
        _memory_list,
    ),
    _spec(
        "memory_forget",
        "Forget one of your memory notes when he says it is wrong or no longer true. "
        "CLI: opendj oj memory forget <id>; MCP: assistant_memory.",
        {"note_id": {"type": "integer", "minimum": 1, "description": "The note's id (memory_list)."}},
        ["note_id"],
        _memory_forget,
    ),
)
