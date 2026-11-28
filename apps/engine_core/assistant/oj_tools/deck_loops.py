"""Play loops, beat jumps and hot cues on a deck through the shared command bus.

Each tool is the typed OJ twin of its existing CLI verb, and the CLI parser
builds the order, so ``opendj <verb>``, MCP ``command`` and OJ send the same
thing. Beat sizes and hot cue slots are checked against the CLI catalog.
Hot cue editing stays in ``hot_cues.py``; this module only plays them.
"""

from __future__ import annotations

from typing import Any

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec
from apps.engine_core.assistant.oj_tools._args import text_arg
from apps.engine_core.assistant.oj_tools._orders import _cli_order as _order
from apps.engine_core.assistant.oj_tools.decks import _deck, _post
from apps.opendj_cli.catalog import SLOT_VALUES


def _beats(args: dict[str, Any]) -> str:
    value = args.get("beats")
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ToolFailure("invalid_arguments", f"beats must be a number, got {value!r}")
    return str(int(value)) if float(value).is_integer() else str(value)


async def _deck_beat_loop(ctx: ToolContext, args: dict[str, Any]) -> Any:
    return await _post(ctx, _order(["beat_loop", str(_deck(args)), _beats(args)]))


async def _deck_loop_exit(ctx: ToolContext, args: dict[str, Any]) -> Any:
    return await _post(ctx, _order(["loop_exit", str(_deck(args))]))


async def _deck_beat_jump(ctx: ToolContext, args: dict[str, Any]) -> Any:
    return await _post(ctx, _order(["beat_jump", str(_deck(args)), _beats(args)]))


async def _deck_hot_cue_trigger(ctx: ToolContext, args: dict[str, Any]) -> Any:
    deck = _deck(args)
    slot = text_arg(args, "slot", required=True)
    if slot not in SLOT_VALUES:
        raise ToolFailure("invalid_arguments", f"slot must be one of {', '.join(SLOT_VALUES)}, got {slot!r}")
    return await _post(ctx, _order(["hot_cue_trigger", str(deck), slot]))


_DECK = {"type": "integer", "minimum": 1, "maximum": 4, "description": "Deck number 1 through 4."}
_BEATS = {"type": "number", "description": "Size in beats."}


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="deck_beat_loop",
        description="Start a beat loop of the given size on a deck. CLI: opendj beat_loop <deck> <beats>; MCP: command.",
        parameters={
            "type": "object",
            "properties": {"deck": _DECK, "beats": _BEATS},
            "required": ["deck", "beats"],
        },
        gate="confirm",
        run=_deck_beat_loop,
    ),
    ToolSpec(
        name="deck_loop_exit",
        description="Exit the active loop on a deck. CLI: opendj loop_exit <deck>; MCP: command.",
        parameters={"type": "object", "properties": {"deck": _DECK}, "required": ["deck"]},
        gate="confirm",
        run=_deck_loop_exit,
    ),
    ToolSpec(
        name="deck_beat_jump",
        description="Jump a deck by whole beats (or +-0.5). CLI: opendj beat_jump <deck> <beats>; MCP: command.",
        parameters={
            "type": "object",
            "properties": {"deck": _DECK, "beats": _BEATS},
            "required": ["deck", "beats"],
        },
        gate="confirm",
        run=_deck_beat_jump,
    ),
    ToolSpec(
        name="deck_hot_cue_trigger",
        description="Play a stored hot cue on a deck. CLI: opendj hot_cue_trigger <deck> <slot>; MCP: command.",
        parameters={
            "type": "object",
            "properties": {"deck": _DECK, "slot": {"type": "string", "enum": list(SLOT_VALUES)}},
            "required": ["deck", "slot"],
        },
        gate="confirm",
        run=_deck_hot_cue_trigger,
    ),
)
