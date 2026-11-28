"""OJ's saved pair transition tools against a real engine on loopback (oj_tool_rig).

[if] OJ cannot save, read back and forget a pair's transition [then] "remember this mix" is a lie, [else stop].
"""

from __future__ import annotations

import typing
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.api import ALL_TOOLS
from apps.engine_core.assistant.oj_tools import pair_transitions
from apps.webui.server.routes import pair_transition as pair_route
from tests.autodj.test_pair_memory import plan_document
from tests.engine_core.oj_tool_rig import OjRig, oj_rig

PAIR = {"out": "oj-001", "in": "oj-003"}


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[OjRig]:
    with oj_rig(tmp_path) as running:
        yield running


def _plan(**overrides: Any) -> dict[str, Any]:
    return plan_document(PAIR["out"], PAIR["in"], **overrides)


def _failure(rig: OjRig, name: str, args: dict[str, Any]) -> ToolFailure:
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool(name, args)
    return caught.value


def test_a_saved_plan_is_what_get_returns(rig: OjRig) -> None:
    """[if] OJ saves a plan for a pair [then] pair_transition_get returns that plan with source edited, [else stop]."""
    saved = rig.run_tool("pair_transition_save", {"plan": _plan(fade_bars=4.0)})
    got = rig.run_tool("pair_transition_get", PAIR)
    assert got == saved
    assert got["plan"]["events"][1]["over_bars"] == 4.0
    assert (got["meta"]["out_track_id"], got["meta"]["in_track_id"]) == ("oj-001", "oj-003")
    assert (got["meta"]["source"], got["meta"]["style"], got["meta"]["times_played"]) == ("edited", "crossfade", 0)


def test_get_moves_the_saved_plan_onto_the_decks_given(rig: OjRig) -> None:
    """[if] pair_transition_get gets out_deck 2 and in_deck 1 [then] the plan comes back on those decks, [else stop]."""
    rig.run_tool("pair_transition_save", {"plan": _plan(), "source": "planner", "style": "long blend"})
    moved = rig.run_tool("pair_transition_get", {**PAIR, "out_deck": 2, "in_deck": 1})
    assert (moved["plan"]["out"]["deck"], moved["plan"]["in"]["deck"]) == (2, 1)
    assert (moved["meta"]["source"], moved["meta"]["style"]) == ("planner", "long blend")


def test_a_forgotten_pair_reports_none_saved(rig: OjRig) -> None:
    """[if] OJ forgets a saved pair [then] get and a second forget fail engine_error naming 404, [else stop]."""
    rig.run_tool("pair_transition_save", {"plan": _plan()})
    assert rig.run_tool("pair_transition_forget", PAIR) == {"forgotten": True, **PAIR}
    for name in ("pair_transition_get", "pair_transition_forget"):
        failure = _failure(rig, name, PAIR)
        assert failure.code == "engine_error"
        assert "404" in str(failure) and "pair_transition_not_found" in str(failure)


def test_a_document_that_is_not_a_plan_is_refused_and_not_stored(rig: OjRig) -> None:
    """[if] pair_transition_save gets a non-plan [then] it fails engine_error naming 422 and nothing is saved, [else stop]."""
    failure = _failure(rig, "pair_transition_save", {"plan": {"style": "crossfade"}})
    assert failure.code == "engine_error" and "422" in str(failure)
    assert "404" in str(_failure(rig, "pair_transition_get", PAIR))


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("pair_transition_get", {"out": "oj-001"}),
        ("pair_transition_get", {**PAIR, "out_deck": 2}),
        ("pair_transition_get", {**PAIR, "out_deck": 5, "in_deck": 1}),
        ("pair_transition_forget", {"out": " ", "in": "oj-003"}),
        ("pair_transition_save", {"plan": "crossfade please"}),
        ("pair_transition_save", {"plan": plan_document(), "source": "oj"}),
        ("pair_transition_save", {"plan": {k: v for k, v in plan_document().items() if k != "style"}}),
    ],
)
def test_bad_arguments_fail_before_any_call(rig: OjRig, name: str, args: dict[str, Any]) -> None:
    """[if] a pair tool gets a missing id, a lone or out-of-range deck, a bad plan or source [then] invalid_arguments, [else stop]."""
    assert _failure(rig, name, args).code == "invalid_arguments"


def test_the_write_tools_are_gated_confirm_and_get_is_read() -> None:
    """[if] the pair tools are listed [then] save and forget are gated confirm and get is read, [else stop]."""
    gates = {tool.name: tool.gate for tool in ALL_TOOLS if tool.name.startswith("pair_transition_")}
    assert gates == {
        "pair_transition_get": "read",
        "pair_transition_save": "confirm",
        "pair_transition_forget": "confirm",
    }


def test_the_source_enum_is_the_routes_own_literal() -> None:
    """[if] the tool's source values drift from the route's Source literal [then] OJ offers a value the route refuses, [else stop]."""
    assert typing.get_args(pair_route.Source) == pair_transitions.SOURCES
    assert pair_transitions.DEFAULT_SOURCE in pair_transitions.SOURCES
