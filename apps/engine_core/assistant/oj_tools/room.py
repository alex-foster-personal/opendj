"""OJ reads what the room hears before it says anything about the music.

``room_read`` returns ``GET /api/v1/state/room``: whether the master output is
actually audible (the page's measured level, not a deck flag) and why, the
live decks, whether Auto DJ is on and its next transition armed, and per deck
the duration, time left, an ``ended`` flag and whether stems are loaded.
"""

from __future__ import annotations

from typing import Any

from apps.engine_core.assistant.agent_contract import ToolContext, ToolSpec
from apps.engine_core.assistant.core_tools import engine_json

ROOM_PATH: str = "/api/v1/state/room"


async def read_room(ctx: ToolContext) -> Any:
    """The room summary, for this tool and for read-backs after an action."""
    return await engine_json(ctx, "GET", ROOM_PATH)


async def _room_read(ctx: ToolContext, _args: dict[str, Any]) -> Any:
    return await read_room(ctx)


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="room_read",
        description=(
            "What the room hears now: audible (measured master output, with the reason), live decks, "
            "Auto DJ on and next transition armed, and per deck duration_ms, remaining_ms, ended and stems "
            "(loaded, loading, not_loaded, none). Read this before saying music is playing; never play a "
            "deck whose ended is true (it restarts from 0). CLI: opendj room; MCP: room_state."
        ),
        parameters={"type": "object", "properties": {}},
        gate="read",
        run=_room_read,
    ),
)
