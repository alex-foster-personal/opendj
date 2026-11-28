"""OJ's transition tools against a real engine on loopback, with the page double claiming orders.

[if] transition_plan sends an order or start, arm or cancel skip the approval or the page [then] OJ mixes unasked, [else stop].
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.oj_tools.transitions import PLAN_FIELDS
from tests.engine_core.oj_tool_rig import OjRig, oj_rig
from tests.engine_core.test_assistant_agent import (  # noqa: F401  # clean_env is a fixture
    USER,
    Page,
    Upstream,
    call_frames,
    clean_env,
    text_frames,
)
from tests.engine_core.test_assistant_agent import rig as agent_rig

#: The order transition_plan hands the model; the engine passes a plan through to the page unread.
PLAN_ORDER: dict[str, Any] = {"plan": {"id": "plan-oj-13705", "prepare": [], "events": []}}


@dataclass
class LoadedPage(Page):
    """The page double with oj-001 playing on deck 1 and oj-002 cued on deck 2."""

    def publish(self) -> None:
        decks = {
            "1": {"stable_id": "oj-001", "playing": True, "position": {"ms": 60_000}},
            "2": {"stable_id": "oj-002", "playing": False, "position": {"ms": 0}},
        }
        document = {"client_open": True, "decks": decks}
        assert httpx.put(f"{self.base}/api/v1/state/ui-mirror", json=document).status_code == 202


@contextmanager
def _rig_and_page(tmp_path: Path) -> Iterator[tuple[OjRig, LoadedPage]]:
    with oj_rig(tmp_path) as rig, LoadedPage(rig.base_url).open() as page:
        yield rig, page


def _payloads(page: Page) -> list[tuple[str, Any]]:
    return [(order["kind"], order["payload"]) for order in page.orders]


def test_planning_between_two_loaded_decks_answers_a_plan_and_sends_no_order(tmp_path: Path) -> None:
    """[if] OJ plans deck 1 into deck 2 [then] it gets the plan answer and the page gets no order, [else stop]."""
    with _rig_and_page(tmp_path) as (rig, page):
        result = rig.run_tool("transition_plan", {"out_deck": 1, "in_deck": 2, "intent": "energy_up"})
    assert tuple(result) == PLAN_FIELDS
    assert result["intent"] == "energy_up"
    # The seed has no analysis, so the planner answers its no-plan form: order null, reason named. Which
    # reason depends on how the engine reports the missing state db (#14524 calls it an engine outage).
    assert result["order"] is None and result["pick"] is None
    assert any(why in result["reason"] for why in ("no usable analysis", "could not read track")), result
    assert page.orders == []


def test_starting_the_plan_reaches_the_page_only_after_approval(
    tmp_path: Path,
    clean_env: pytest.MonkeyPatch,  # noqa: F811  # the agent suite's fixture, imported above
) -> None:
    """[if] OJ calls transition_start and the user approves [then] the page gets one plan order, none before, [else stop]."""
    upstream = Upstream(
        script=[
            call_frames(("s1", "transition_start", json.dumps({"order": PLAN_ORDER}))),
            text_frames("Started."),
        ]
    )
    with agent_rig(tmp_path, clean_env, upstream) as r, Page(r.engine).open() as page:
        held = r.run([USER])
        assert [e.type for e in held][-2:] == ["confirm", "done"] and page.orders == []
        history = [USER, *[e.message.model_dump(exclude_none=True) for e in held if e.type == "message"]]
        events = r.run(history, approved=["s1"])
    result = next(e for e in events if e.type == "tool_result")
    assert result.ok is True, result.error
    assert _payloads(page) == [("plan", PLAN_ORDER["plan"])]


def test_cancel_sends_auto_play_next_cancel(tmp_path: Path) -> None:
    """[if] OJ cancels [then] the page receives exactly one auto_play_next_cancel, [else stop]."""
    with _rig_and_page(tmp_path) as (rig, page):
        result = rig.run_tool("transition_cancel", {})
    assert result == {"steps": [{"status": "succeeded"}]}
    assert _payloads(page) == [("single", {"type": "auto_play_next_cancel"})]


def test_arm_next_sends_the_page_s_own_command_shape(tmp_path: Path) -> None:
    """[if] OJ arms the next transition out of deck 1 [then] the page gets auto_play_next_arm with every argument given, [else stop]."""
    with _rig_and_page(tmp_path) as (rig, page):
        rig.run_tool("transition_arm_next", {})
        rig.run_tool("transition_arm_next", {"intent": "wind_down", "out_deck": 1, "in_deck": 2, "from_ms": 90_000})
    assert _payloads(page) == [
        ("single", {"type": "auto_play_next_arm"}),
        (
            "single",
            {"type": "auto_play_next_arm", "intent": "wind_down", "out_deck": 1, "in_deck": 2, "from_ms": 90_000.0},
        ),
    ]


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("transition_plan", {"out_deck": 1, "in_deck": 1}),
        ("transition_plan", {"out_deck": 1}),
        ("transition_plan", {"out_deck": 1, "in_deck": 2, "intent": "faster"}),
        ("transition_start", {"order": {"single": {"type": "play", "deck": 1}}}),
        ("transition_start", {"order": {"plan": "plan-1"}}),
        ("transition_arm_next", {"out_deck": 2}),
        ("transition_arm_next", {"from_ms": -1}),
    ],
)
def test_bad_arguments_fail_before_anything_reaches_the_page(tmp_path: Path, name: str, args: dict[str, Any]) -> None:
    """[if] a malformed transition call is sent anyway [then] the page sees an order the user never meant, [else stop]."""
    with _rig_and_page(tmp_path) as (rig, page), pytest.raises(ToolFailure) as failure:
        rig.run_tool(name, args)
    assert failure.value.code == "invalid_arguments"
    assert page.orders == []


def test_only_planning_runs_without_approval(tmp_path: Path) -> None:
    """[if] start, arm or cancel is a read tool [then] OJ changes the mix with no approval, [else stop]."""
    with oj_rig(tmp_path) as rig:
        gates = {
            name: rig.tool(name).gate
            for name in ("transition_plan", "transition_start", "transition_arm_next", "transition_cancel")
        }
    assert gates == {
        "transition_plan": "read",
        "transition_start": "confirm",
        "transition_arm_next": "confirm",
        "transition_cancel": "confirm",
    }
