"""Rules-first per-action classifier: run / ask / alternatives (OJ-16968)."""

from __future__ import annotations

import asyncio
import time

from apps.engine_core.assistant.action_classifier import classify
from apps.engine_core.assistant.agent import _Loop, alternative_choices
from apps.engine_core.assistant.agent_contract import (
    AgentIn,
    AgentMessage,
    ApprovedAlternative,
    ToolCall,
    ToolContext,
    ToolResultEvent,
    ToolSpec,
)
from apps.engine_core.assistant.core_tools import hearing_from_mirror

import pytest

DECKS_TICKED = frozenset({"decks"})
VIEW_TICKED = frozenset({"view"})
ASK_NOTHING = frozenset()

require = pytest.mark.requirement("OJ-16968")


def _call(name: str, **arguments: object) -> ToolCall:
    return ToolCall(id="c1", name=name, arguments=arguments)


@require
def test_audible_load_offers_the_free_deck_in_the_alternative_colour() -> None:
    """[if] OJ wants to load onto an audible deck and a free deck exists [then] the classifier says alternatives, the offer retargets onto the free deck, and its style is alternative, [else stop]."""
    call = _call("deck_load", deck=1, stable_id="track-9")
    classif = classify(call, DECKS_TICKED, frozenset({1}), (3, 4))
    assert classif.verdict == "alternatives"
    assert [item.style for item in classif.alternatives] == ["alternative", "alternative"]
    assert [item.label for item in classif.alternatives] == ["Load onto deck 3", "Load onto deck 4"]
    assert classif.alternatives[0].id == "c1:alt-deck-3"
    assert classif.alternatives[0].call.name == "deck_load"
    assert classif.alternatives[0].call.arguments == {"deck": 3, "stable_id": "track-9"}
    assert classif.alternatives[0].call.arguments["deck"] != 1


@require
def test_a_command_load_onto_an_audible_deck_is_retargeted_in_the_verb() -> None:
    """[if] the load is a command verb onto an audible deck [then] the alternative rewrites the verb's deck, not the original, [else stop]."""
    call = _call("command", verb="load 2 oj-001")
    classif = classify(call, DECKS_TICKED, frozenset({2}), (4,))
    assert classif.verdict == "alternatives"
    assert classif.alternatives[0].call.arguments["verb"] == "load 4 oj-001"


@require
def test_view_change_with_view_ticked_runs_with_no_card() -> None:
    """[if] a view change has Approvals ticked for view [then] the classifier says run, [else stop]."""
    call = _call("view_open", place="library")
    classif = classify(call, VIEW_TICKED, frozenset({1}), (3,))
    assert classif.verdict == "run"
    assert classif.alternatives == []


@require
def test_a_group_set_to_ask_can_never_be_turned_into_run() -> None:
    """[if] a group's approvals are unset [then] the classifier never says run, even for a view change or a load onto a free deck, [else stop]."""
    view = classify(_call("view_open", place="library"), ASK_NOTHING, frozenset(), ())
    assert view.verdict == "ask"
    quiet_load = classify(_call("deck_load", deck=3, stable_id="t"), ASK_NOTHING, frozenset(), (3,))
    assert quiet_load.verdict == "ask"
    audible_load = classify(_call("deck_load", deck=1, stable_id="t"), ASK_NOTHING, frozenset({1}), (3,))
    assert audible_load.verdict == "alternatives"
    assert audible_load.verdict != "run"


@require
def test_an_audible_load_with_no_free_deck_asks_and_never_runs() -> None:
    """[if] every other deck is audible or playing [then] there is no alternative and the verdict is ask, [else stop]."""
    classif = classify(_call("deck_load", deck=1, stable_id="t"), DECKS_TICKED, frozenset({1, 2, 3, 4}), ())
    assert classif.verdict == "ask"
    assert classif.alternatives == []


@require
def test_the_rules_path_classifies_in_under_50ms() -> None:
    """[if] one rules classify takes 50 ms or more [then] the fast path is no longer fast, [else stop]."""
    call = _call("deck_load", deck=1, stable_id="t")
    started = time.perf_counter()
    classify(call, DECKS_TICKED, frozenset({1}), (3, 4))
    elapsed = time.perf_counter() - started
    assert elapsed < 0.05, f"rules classify took {elapsed * 1000:.1f} ms"


@require
def test_hearing_lists_empty_decks_before_stopped_ones() -> None:
    """[if] a stopped loaded deck is offered before an empty one [then] the free-deck order disagrees with pick_free_deck, [else stop]."""
    audible, audible_decks, free = hearing_from_mirror(
        {
            "mirror_stale": False,
            "decks": {
                "1": {"playing": True, "audible": True, "stable_id": "now"},
                "2": {"playing": False, "audible": False, "stable_id": "parked"},
                "3": {"playing": False, "audible": False, "stable_id": None},
            },
        }
    )
    assert audible_decks == frozenset({1})
    assert free == (3, 2)


@require
def test_alternative_choices_reject_a_call_that_is_also_approved() -> None:
    """[if] the client approves the original and an alternative [then] the history is rejected, [else stop]."""
    call = _call("deck_load", deck=1, stable_id="t")
    payload = AgentIn(
        messages=[AgentMessage(role="assistant", tool_calls=[call])],
        approved_tool_call_ids=["c1"],
        approved_alternatives=[ApprovedAlternative(call_id="c1", alternative_id="c1:alt-deck-3")],
    )
    with pytest.raises(ValueError, match="cannot be both approved and an alternative"):
        alternative_choices(payload, [call])


@require
def test_choosing_an_alternative_runs_the_retargeted_call_and_answers_the_original_id() -> None:
    """[if] the user picks the free-deck button [then] that rewritten call runs and the tool result answers the held call, [else stop]."""
    ran: list[dict[str, object]] = []

    async def run(_ctx: ToolContext, args: dict[str, object]) -> dict[str, object]:
        ran.append(args)
        return {"loaded": args["deck"]}

    call = _call("deck_load", deck=1, stable_id="t")
    ctx = ToolContext(
        base_url="http://127.0.0.1:9",
        audible=True,
        preapproved=DECKS_TICKED,
        audible_decks=frozenset({1}),
        free_decks=(3,),
    )
    loop = _Loop(
        history=[AgentMessage(role="assistant", tool_calls=[call])],
        tools={
            "deck_load": ToolSpec(
                name="deck_load",
                description="load",
                parameters={"type": "object"},
                gate="confirm",
                run=run,
            )
        },
        ctx=ctx,
    )

    async def once() -> list[object]:
        return [event async for event in loop.resolve_held([call], set(), {"c1": "c1:alt-deck-3"})]

    events = asyncio.run(once())
    assert ran == [{"deck": 3, "stable_id": "t"}]
    result = next(event for event in events if isinstance(event, ToolResultEvent))
    assert result.call_id == "c1"
    assert result.ok is True


@require
def test_a_gone_alternative_fails_clearly_and_does_not_run_the_original_load() -> None:
    """[if] the free deck is gone when the user presses the alternative [then] the original audible load must not run, [else stop]."""
    ran: list[dict[str, object]] = []

    async def run(_ctx: ToolContext, args: dict[str, object]) -> dict[str, object]:
        ran.append(args)
        return args

    call = _call("deck_load", deck=1, stable_id="t")
    ctx = ToolContext(
        base_url="http://127.0.0.1:9",
        audible=True,
        preapproved=DECKS_TICKED,
        audible_decks=frozenset({1}),
        free_decks=(),
    )
    loop = _Loop(
        history=[AgentMessage(role="assistant", tool_calls=[call])],
        tools={
            "deck_load": ToolSpec(
                name="deck_load",
                description="load",
                parameters={"type": "object"},
                gate="confirm",
                run=run,
            )
        },
        ctx=ctx,
    )

    async def once() -> ToolResultEvent:
        events = [event async for event in loop.resolve_held([call], set(), {"c1": "c1:alt-deck-3"})]
        return next(event for event in events if isinstance(event, ToolResultEvent))

    result = asyncio.run(once())
    assert ran == []
    assert result.ok is False
    assert result.error is not None
    assert result.error.code == "alternative_unavailable"
