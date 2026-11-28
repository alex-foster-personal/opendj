"""OJ checks before it says done: every action that should change what is heard carries the room read-back.

In the megamac wargame OJ said "running smoothly" and "everything is set!" over
silence, and replayed a finished track (which restarts it from 0). So:

- After an action that should change what the room hears (play, Auto DJ on or
  off, arm or start a transition, start a set, or a ``command`` order with one
  of those steps), the tool waits for the page's next mirrors and returns the
  room read-back inside its own result (``room``): audible or not and why, live
  decks, Auto DJ on and next transition armed, and each loaded deck's time
  left. The model cannot skip a check that is part of the result.
- Play on a deck whose track has ended is refused before anything is sent,
  with the reason and the next sensible step.
- A stem action (mute, solo, level, by tool or ``command``) on a deck whose
  stems are not loaded, or whose track has none, is refused with what to do
  instead of failing as ``command_failed``.

:func:`with_readback` wraps the tool table once (``api.ALL_TOOLS``); tool
modules stay as they are.
"""

from __future__ import annotations

import asyncio
import shlex
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure, ToolRun, ToolSpec
from apps.engine_core.assistant.oj_tools.room import read_room
from apps.opendj_cli.orders import single
from apps.opendj_cli.verbs import InvocationError, parse_invocation

#: Tools whose success should change what the room hears.
READBACK_TOOLS: frozenset[str] = frozenset(
    {
        "deck_play",
        "autoplay_set",
        "autoplay_arm_next",
        "autoplay_decide_now",
        "transition_start",
        "transition_arm_next",
        "set_run",
    }
)
#: ``command`` steps that should change what the room hears.
READBACK_STEP_TYPES: frozenset[str] = frozenset({"play", "autoplay", "auto_play_next_arm", "transition_start"})
#: Stem tools and ``command`` step types that need the deck's stems loaded.
STEM_TOOLS: frozenset[str] = frozenset({"stem_mute", "stem_solo", "stem_level"})
STEM_STEP_TYPES: frozenset[str] = frozenset({"stem_mute", "stem_solo", "stem_gain", "stem_fx_send", "stem_eq_mode"})
#: Long enough for two page mirror publishes (about 1 s apart) after the action.
READBACK_SETTLE_S: float = 2.0

ROOM_TRUTH_PROMPT: str = (
    "Never say music is playing, a set is running, Auto DJ will mix, or a note is written unless a tool result "
    "in this reply says so. After play, Auto DJ, a transition or a set start, read the `room` in that tool's "
    "result: if `audible` is false, say the room is silent and why, and fix it or ask. If "
    "`next_transition_armed` is false while Auto DJ is on, say the next mix is not armed yet. A deck whose "
    "`ended` is true has finished: never play it again; load the next track instead."
)


def _steps(value: Any) -> Iterable[Mapping[str, Any]]:
    """Every step dict inside an order, however it nests."""
    if isinstance(value, Mapping):
        if isinstance(value.get("type"), str):
            yield value
        for child in value.values():
            yield from _steps(child)
    elif isinstance(value, list):
        for child in value:
            yield from _steps(child)


def _play_decks(name: str, args: Mapping[str, Any], order: Any) -> list[int]:
    """Decks this call would start playing."""
    if name == "deck_play" and isinstance(args.get("deck"), int):
        return [int(args["deck"])]
    return [
        int(step["deck"])
        for step in _steps(order)
        if step.get("type") == "play" and step.get("playing") is True and isinstance(step.get("deck"), int)
    ]


def _stem_decks(name: str, args: Mapping[str, Any], order: Any) -> list[int]:
    """Decks this call would change stems on."""
    if name in STEM_TOOLS and isinstance(args.get("deck"), int):
        return [int(args["deck"])]
    return [
        int(step["deck"])
        for step in _steps(order)
        if step.get("type") in STEM_STEP_TYPES and isinstance(step.get("deck"), int)
    ]


def _wants_readback(name: str, order: Any) -> bool:
    return name in READBACK_TOOLS or any(step.get("type") in READBACK_STEP_TYPES for step in _steps(order))


def compact_room(room: Mapping[str, Any]) -> dict[str, Any]:
    """The read-back fields a reply needs, loaded decks only."""
    raw = room.get("decks")
    decks: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    return {
        "audible": room.get("audible"),
        "audible_reason": room.get("audible_reason"),
        "live_decks": room.get("live_decks"),
        "autoplay_on": room.get("autoplay_on"),
        "next_transition_armed": room.get("next_transition_armed"),
        "decks": {
            number: {key: deck.get(key) for key in ("title", "playing", "remaining_ms", "ended")}
            for number, deck in decks.items()
            if isinstance(deck, Mapping) and deck.get("stable_id")
        },
    }


async def _room_or_none(ctx: ToolContext) -> dict[str, Any] | None:
    try:
        room = await read_room(ctx)
    except ToolFailure:
        return None
    return room if isinstance(room, dict) else None


async def refuse_ended_play(ctx: ToolContext, decks: list[int]) -> None:
    """Refuse play on a deck whose track has ended: it would restart from 0 and clash with what is live."""
    if not decks:
        return
    room = await _room_or_none(ctx)
    if room is None:
        return
    for deck in decks:
        state = room["decks"].get(str(deck)) or {}
        if state.get("ended") is True:
            live = room.get("live_decks") or []
            then = f"deck {live[0]} is live; " if live else ""
            raise ToolFailure(
                "invalid_arguments",
                f"deck {deck} has finished its track ({state.get('title') or 'unknown'}); playing it restarts it "
                f"from the start. {then}load the next track onto a free deck and play or mix into that instead.",
            )


def command_order(args: Mapping[str, Any]) -> Any:
    """The order a ``command`` call sends (its ``order``, or its ``verb`` parsed as the tool does); None if unparseable."""
    if isinstance(args.get("order"), Mapping):
        return args["order"]
    verb = args.get("verb")
    if not isinstance(verb, str):
        return None
    try:
        return single(parse_invocation(shlex.split(verb)))
    except (InvocationError, ValueError):
        return None


def _stem_refusal(deck: int, state: Mapping[str, Any]) -> str | None:
    """Why a stem action on this deck cannot work and what to do; None when loaded or the page did not say."""
    stems = state.get("stems") or {}
    kind = stems.get("state")
    if kind in (None, "unknown", "loaded"):
        return None
    if not state.get("stable_id"):
        return f"deck {deck} has no track loaded; load a track first."
    if kind == "none":
        title = state.get("title") or "this track"
        return (
            f"deck {deck}'s track ({title}) has no stems, so stem actions cannot work on it; "
            "make them with stems_generate, or use a track that has stems."
        )
    if kind == "loading":
        return f"deck {deck}'s stems are still loading; wait a few seconds and try again."
    return f"deck {deck}'s stems are not loaded; load them first with command verb 'stem_load {deck}', then try again."


async def refuse_stemless(ctx: ToolContext, decks: list[int]) -> None:
    """Refuse a stem action on a deck without loaded stems, saying what to do."""
    if not decks:
        return
    room = await _room_or_none(ctx)
    if room is None:
        return
    for deck in decks:
        reason = _stem_refusal(deck, room["decks"].get(str(deck)) or {})
        if reason is not None:
            raise ToolFailure("invalid_arguments", reason)


def _wrap(spec: ToolSpec) -> ToolSpec:
    inner: ToolRun = spec.run

    async def run(ctx: ToolContext, args: dict[str, Any]) -> Any:
        order = command_order(args) if spec.name == "command" else None
        await refuse_ended_play(ctx, _play_decks(spec.name, args, order))
        await refuse_stemless(ctx, _stem_decks(spec.name, args, order))
        result = await inner(ctx, args)
        if not _wants_readback(spec.name, order):
            return result
        await asyncio.sleep(READBACK_SETTLE_S)
        room = await _room_or_none(ctx)
        readback: dict[str, Any] = (
            compact_room(room) if room is not None else {"audible": None, "audible_reason": "no performance page"}
        )
        return {**result, "room": readback} if isinstance(result, dict) else {"result": result, "room": readback}

    return replace(spec, run=run)


def with_readback(tools: tuple[ToolSpec, ...]) -> tuple[ToolSpec, ...]:
    """The tool table with play-type tools and ``command`` checking the room before and after."""
    wrapped = READBACK_TOOLS | STEM_TOOLS | {"command"}
    return tuple(_wrap(spec) if spec.name in wrapped else spec for spec in tools)


__all__ = [
    "READBACK_SETTLE_S",
    "READBACK_STEP_TYPES",
    "READBACK_TOOLS",
    "ROOM_TRUTH_PROMPT",
    "STEM_STEP_TYPES",
    "STEM_TOOLS",
    "command_order",
    "compact_room",
    "refuse_ended_play",
    "refuse_stemless",
    "with_readback",
]
