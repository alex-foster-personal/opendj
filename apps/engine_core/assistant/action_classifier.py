"""Per-action verdict for a held OJ tool call: run, ask, or offer alternatives.

Rules only, no model. The three acceptance lines of #16814:

- A load (or unload) onto an audible deck is never ``run``. When a free deck
  exists the card offers retargeting onto that deck as an alternative.
- A view change with the view group ticked is ``run`` (no card).
- A group set to ask can never be turned into ``run``.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field

from apps.engine_core.assistant.agent_contract import AlternativeOffer, ToolCall
from apps.engine_core.assistant.approval_modes import preapproved

Verdict = Literal["run", "ask", "alternatives"]

# Verbs that put a track on a deck or empty one, matching approval_modes.
_LOAD_UNLOAD_VERBS = frozenset({"load", "load_play_intent", "unload", "deck_move"})
_DECK_TOOLS = frozenset({"deck_load", "command"})
_VERB_RE = re.compile(r"^(?P<head>\s*(?:load_play_intent|load|unload|deck_move)\s+)(?P<deck>\d+)\b", re.I)


class Classification(BaseModel):
    """The verdict for one tool call, plus any alternative buttons to put on the card."""

    verdict: Verdict
    alternatives: list[AlternativeOffer] = Field(default_factory=list)


def classify(
    call: ToolCall,
    ticked: frozenset[str],
    audible_decks: frozenset[int],
    free_decks: Sequence[int] = (),
) -> Classification:
    """Decide run / ask / alternatives for ``call``. Never returns ``run`` when ``preapproved`` is False."""
    if preapproved(call, ticked, audible_decks):
        return Classification(verdict="run")
    alternatives = _load_alternatives(call, audible_decks, free_decks)
    if alternatives:
        return Classification(verdict="alternatives", alternatives=alternatives)
    return Classification(verdict="ask")


def _load_alternatives(
    call: ToolCall, audible_decks: frozenset[int], free_decks: Sequence[int]
) -> list[AlternativeOffer]:
    if call.name not in _DECK_TOOLS:
        return []
    target = _target_deck(call)
    if target is None or target not in audible_decks:
        return []
    offers: list[AlternativeOffer] = []
    for deck in free_decks:
        if deck == target:
            continue
        rewritten = _retarget(call, deck)
        if rewritten is None:
            continue
        offers.append(
            AlternativeOffer(
                id=f"{call.id}:alt-deck-{deck}",
                label=f"Load onto deck {deck}",
                style="alternative",
                call=rewritten,
            )
        )
    return offers


def _target_deck(call: ToolCall) -> int | None:
    if call.name == "deck_load":
        return _as_deck(call.arguments.get("deck"))
    if call.name == "command":
        verb = call.arguments.get("verb")
        if isinstance(verb, str):
            tokens = verb.split()
            if len(tokens) >= 2 and tokens[0].lower() in _LOAD_UNLOAD_VERBS:
                return _as_deck(tokens[1])
        return _first_deck(call.arguments.get("order"))
    return None


def _retarget(call: ToolCall, deck: int) -> ToolCall | None:
    arguments = copy.deepcopy(dict(call.arguments))
    if call.name == "deck_load":
        arguments["deck"] = deck
        return ToolCall(id=f"{call.id}:alt-deck-{deck}", name=call.name, arguments=arguments)
    if call.name == "command":
        verb = arguments.get("verb")
        if isinstance(verb, str) and _VERB_RE.match(verb):
            arguments["verb"] = _VERB_RE.sub(lambda m: f"{m.group('head')}{deck}", verb, count=1)
        elif "order" in arguments:
            if not _replace_deck(arguments["order"], deck):
                return None
        else:
            return None
        return ToolCall(id=f"{call.id}:alt-deck-{deck}", name=call.name, arguments=arguments)
    return None


def _replace_deck(node: Any, deck: int) -> bool:
    """Rewrite the first integer ``deck`` field in an order tree. Returns whether one was found."""
    if isinstance(node, Mapping):
        if "deck" in node and _as_deck(node["deck"]) is not None:
            node["deck"] = deck
            return True
        return any(_replace_deck(value, deck) for value in node.values())
    if isinstance(node, list):
        return any(_replace_deck(item, deck) for item in node)
    return False


def _first_deck(node: Any) -> int | None:
    if isinstance(node, Mapping):
        if (deck := _as_deck(node.get("deck"))) is not None:
            return deck
        for value in node.values():
            if (deck := _first_deck(value)) is not None:
                return deck
    elif isinstance(node, list):
        for item in node:
            if (deck := _first_deck(item)) is not None:
                return deck
    return None


def _as_deck(raw: object) -> int | None:
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if isinstance(raw, str) and raw.strip().isdigit():
        value = int(raw.strip())
        return value if value > 0 else None
    return None


__all__ = ["Classification", "classify"]
