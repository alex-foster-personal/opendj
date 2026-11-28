"""Drive beat FX and colour FX through the shared command bus.

Each tool is the typed OJ twin of its existing CLI verb, and the CLI parser
builds the order, so ``opendj beat_fx``/``opendj color_fx``, MCP ``command`` and
OJ send the same thing. Every enum comes from the CLI catalog, so "echo out
deck 2 over 4 beats" is one typed call.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec
from apps.engine_core.assistant.oj_tools._orders import _cli_order as _order
from apps.engine_core.assistant.oj_tools.decks import _post
from apps.opendj_cli.catalog import BEAT_FX_EFFECT_VALUES, BEAT_FX_TARGET_VALUES, COLOR_FX_EFFECT_VALUES


def _choice(args: dict[str, Any], name: str, allowed: Sequence[str]) -> str | None:
    value = args.get(name)
    if value is None:
        return None
    text = str(value) if isinstance(value, int) and not isinstance(value, bool) else value
    if text not in allowed:
        raise ToolFailure("invalid_arguments", f"{name} must be one of {', '.join(allowed)}, got {value!r}")
    return text


def _number(args: dict[str, Any], name: str) -> str | None:
    value = args.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ToolFailure("invalid_arguments", f"{name} must be a number, got {value!r}")
    return str(int(value)) if float(value).is_integer() else str(value)


def _flag(args: dict[str, Any], name: str) -> str | None:
    value = args.get(name)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise ToolFailure("invalid_arguments", f"{name} must be true or false, got {value!r}")
    return "true" if value else "false"


def _named(pairs: dict[str, str | None]) -> list[str]:
    return [f"{key}={value}" for key, value in pairs.items() if value is not None]


async def _fx_beat(ctx: ToolContext, args: dict[str, Any]) -> Any:
    tokens = _named(
        {
            "target": _choice(args, "target", BEAT_FX_TARGET_VALUES),
            "effect": _choice(args, "effect", BEAT_FX_EFFECT_VALUES),
            "beats": _number(args, "beats"),
            "level": _number(args, "level"),
            "enabled": _flag(args, "enabled"),
        }
    )
    return await _post(ctx, _order(["beat_fx", *tokens]))


async def _fx_color(ctx: ToolContext, args: dict[str, Any]) -> Any:
    deck = _choice(args, "deck", ("1", "2", "3", "4", "all"))
    if deck is None:
        raise ToolFailure("invalid_arguments", "deck is required")
    tokens = _named({"effect": _choice(args, "effect", COLOR_FX_EFFECT_VALUES), "value": _number(args, "value")})
    return await _post(ctx, _order(["color_fx", deck, *tokens]))


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="fx_beat",
        description="Set the beat FX unit: target channel, effect, beats, level and on/off. "
        "CLI: opendj beat_fx [target=] [effect=] [beats=] [level=] [enabled=]; MCP: command.",
        parameters={
            "type": "object",
            "properties": {
                "target": {"type": "string", "enum": list(BEAT_FX_TARGET_VALUES)},
                "effect": {"type": "string", "enum": list(BEAT_FX_EFFECT_VALUES)},
                "beats": {"type": "number", "description": "Beat division, 1/16 to 16."},
                "level": {"type": "number", "minimum": 0, "maximum": 1},
                "enabled": {"type": "boolean"},
            },
        },
        gate="confirm",
        run=_fx_beat,
    ),
    ToolSpec(
        name="fx_color",
        description="Pick a deck's colour FX and optionally set its knob (0.5 = centre, dry). "
        "CLI: opendj color_fx <deck> [effect=] [value=]; MCP: command.",
        parameters={
            "type": "object",
            "properties": {
                "deck": {"type": "string", "enum": ["1", "2", "3", "4", "all"]},
                "effect": {"type": "string", "enum": list(COLOR_FX_EFFECT_VALUES)},
                "value": {"type": "number", "minimum": 0, "maximum": 1},
            },
            "required": ["deck"],
        },
        gate="confirm",
        run=_fx_color,
    ),
)
