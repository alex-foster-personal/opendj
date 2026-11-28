"""Drive the mixer strip (fader, EQ, filter, trim, crossfader, cue, master) through the command bus.

Each tool is the typed OJ twin of its existing CLI verb. The CLI parser builds
the AGENT-03 order and owns every range and enum, so a value it refuses is
``invalid_arguments`` before any request. All gate ``confirm``: they change
what the crowd hears.
"""

from __future__ import annotations

from typing import Any

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolSpec
from apps.engine_core.assistant.oj_tools._orders import _cli_order as _order
from apps.engine_core.assistant.oj_tools.decks import _deck, _post
from apps.opendj_cli.catalog import BAND_VALUES


def _value(args: dict[str, Any]) -> str:
    value = args.get("value")
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ToolFailure("invalid_arguments", f"value must be a number, got {value!r}")
    return str(value)


def _band(args: dict[str, Any]) -> str:
    band = args.get("band")
    if band not in BAND_VALUES:
        raise ToolFailure("invalid_arguments", f"band must be one of {'|'.join(BAND_VALUES)}, got {band!r}")
    return str(band)


def _enabled(args: dict[str, Any]) -> str:
    enabled = args.get("enabled")
    if not isinstance(enabled, bool):
        raise ToolFailure("invalid_arguments", f"enabled must be true or false, got {enabled!r}")
    return "true" if enabled else "false"


async def _mixer_fader(ctx: ToolContext, args: dict[str, Any]) -> Any:
    return await _post(ctx, _order(["fader", str(_deck(args)), _value(args)]))


async def _mixer_eq(ctx: ToolContext, args: dict[str, Any]) -> Any:
    return await _post(ctx, _order(["eq", str(_deck(args)), _band(args), _value(args)]))


async def _mixer_filter(ctx: ToolContext, args: dict[str, Any]) -> Any:
    return await _post(ctx, _order(["filter", str(_deck(args)), _value(args)]))


async def _mixer_trim(ctx: ToolContext, args: dict[str, Any]) -> Any:
    return await _post(ctx, _order(["trim", str(_deck(args)), _value(args)]))


async def _mixer_crossfader(ctx: ToolContext, args: dict[str, Any]) -> Any:
    return await _post(ctx, _order(["crossfader", _value(args)]))


async def _mixer_channel_cue(ctx: ToolContext, args: dict[str, Any]) -> Any:
    return await _post(ctx, _order(["channel_cue", str(_deck(args)), _enabled(args)]))


async def _mixer_master_volume(ctx: ToolContext, args: dict[str, Any]) -> Any:
    return await _post(ctx, _order(["master_volume", _value(args)]))


_DECK = {"type": "integer", "minimum": 1, "maximum": 4, "description": "Deck number 1 through 4."}
_UNIT = {"type": "number", "description": "Unit value; the CLI parser owns the range (opendj help)."}
_DIAL = {"type": "number", "description": "Dial value, centre is neutral; the CLI parser owns the range."}
_BAND = {"type": "string", "enum": list(BAND_VALUES)}


def _params(**properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(properties)}


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="mixer_fader",
        description="Set a deck's channel fader. CLI: opendj fader <deck> <value>; MCP: command.",
        parameters=_params(deck=_DECK, value=_UNIT),
        gate="confirm",
        run=_mixer_fader,
    ),
    ToolSpec(
        name="mixer_eq",
        description="Set one EQ band on a deck; 0 kills the band. CLI: opendj eq <deck> <band> <value>; MCP: command.",
        parameters=_params(deck=_DECK, band=_BAND, value=_DIAL),
        gate="confirm",
        run=_mixer_eq,
    ),
    ToolSpec(
        name="mixer_filter",
        description="Set a deck's colour filter knob. CLI: opendj filter <deck> <value>; MCP: command.",
        parameters=_params(deck=_DECK, value=_DIAL),
        gate="confirm",
        run=_mixer_filter,
    ),
    ToolSpec(
        name="mixer_trim",
        description="Set a deck's trim (input gain) knob. CLI: opendj trim <deck> <value>; MCP: command.",
        parameters=_params(deck=_DECK, value=_DIAL),
        gate="confirm",
        run=_mixer_trim,
    ),
    ToolSpec(
        name="mixer_crossfader",
        description="Set the crossfader position. CLI: opendj crossfader <value>; MCP: command.",
        parameters=_params(value=_UNIT),
        gate="confirm",
        run=_mixer_crossfader,
    ),
    ToolSpec(
        name="mixer_channel_cue",
        description="Turn a deck's headphone cue on or off. CLI: opendj channel_cue <deck> <enabled>; MCP: command.",
        parameters=_params(deck=_DECK, enabled={"type": "boolean"}),
        gate="confirm",
        run=_mixer_channel_cue,
    ),
    ToolSpec(
        name="mixer_master_volume",
        description="Set the master output level. CLI: opendj master_volume <value>; MCP: command.",
        parameters=_params(value=_UNIT),
        gate="confirm",
        run=_mixer_master_volume,
    ),
)
