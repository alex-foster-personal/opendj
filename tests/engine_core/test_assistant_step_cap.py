"""OJ's step cap (OJ-16244): 30 steps a reply, raised by OJ for a big task, warned before it ends.

[if] the cap stays at 8 [then] OJ stops mid-task on every set it runs, [else stop].
[if] the last steps carry no steps_left [then] the pill titles cannot warn him, [else stop].
[if] the cap stops a reply in silence [then] he cannot tell it stopped or how to go on, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from apps.engine_core.assistant.agent import CAP_LINE, LAST_STEP_PROMPT, SAME_AS_BEFORE, raised_cap
from apps.engine_core.assistant.agent_contract import MAX_TOOL_ROUNDS, STEP_CAP_CEILING, AgentMessage
from tests.engine_core.test_assistant_agent import (
    USER,
    Upstream,
    call_frames,
    clean_env,  # noqa: F401  # pytest fixture, used by name
    rig,
)


def _endless(name: str = "status", arguments: str = "{}") -> Upstream:
    return Upstream(script=[call_frames(("s", name, arguments))], repeat_last=True)


@pytest.mark.requirement("OJ-16244")
def test_a_reply_takes_thirty_steps_and_its_last_step_only_talks(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] a reply stops before 30 steps or its last step can call tools [then] OJ stops mid-task in silence, [else stop]."""
    upstream = _endless()
    with rig(tmp_path, clean_env, upstream) as r:
        events = r.run([USER])
    assert MAX_TOOL_ROUNDS == 30 and len(upstream.seen) == 30
    last = upstream.seen[-1]
    assert last["tool_choice"] == "none" and LAST_STEP_PROMPT in last["messages"][0]["content"]
    assert all("tool_choice" not in body for body in upstream.seen[:-1])
    assert (events[-1].type, events[-1].reason, events[-1].step_cap) == ("done", "turn_cap", 30)
    said = "".join(e.delta for e in events if e.type == "text")
    assert said == CAP_LINE.format(cap=30)


@pytest.mark.requirement("OJ-16244")
def test_the_last_three_tool_steps_carry_three_two_one(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] the last tool steps do not carry 3, 2, 1 [then] the pill titles cannot warn him, [else stop]."""
    upstream = _endless()
    with rig(tmp_path, clean_env, upstream) as r:
        events = r.run([USER])
    lefts = [e.steps_left for e in events if e.type == "tool_call"]
    assert lefts[0] == 29 and lefts[-3:] == [3, 2, 1] and len(lefts) == 29


@pytest.mark.requirement("OJ-16244")
def test_oj_raises_its_own_cap_for_a_big_task_up_to_the_ceiling(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] steps_raise is ignored or unbounded [then] a big task stops early or loops on his credit, [else stop]."""
    raise_then_loop = Upstream(
        script=[call_frames(("r", "steps_raise", json.dumps({"steps": 500}))), call_frames(("s", "status", "{}"))],
        repeat_last=True,
    )
    with rig(tmp_path, clean_env, raise_then_loop) as r:
        events = r.run([USER])
    assert len(raise_then_loop.seen) == STEP_CAP_CEILING
    raised = next(e for e in events if e.type == "tool_result" and e.call_id == "r")
    assert raised.result == {"steps_raised_to": STEP_CAP_CEILING, "ceiling": STEP_CAP_CEILING}
    assert events[-1].step_cap == STEP_CAP_CEILING


def test_a_raise_earlier_in_the_conversation_still_holds() -> None:
    history = [AgentMessage(role="tool", tool_call_id="r", content=json.dumps({"steps_raised_to": 60}))]
    assert raised_cap(history) == 60
    assert raised_cap([]) == MAX_TOOL_ROUNDS


@pytest.mark.requirement("OJ-16244")
def test_a_repeated_identical_read_is_answered_same_as_before(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] the same read runs again in one reply [then] OJ burns its steps re-reading, [else stop]."""
    upstream = Upstream(script=[call_frames(("a", "status", "{}")), call_frames(("b", "status", "{}")), []])
    with rig(tmp_path, clean_env, upstream) as r:
        events = r.run([USER])
    results = {e.call_id: e.result for e in events if e.type == "tool_result"}
    assert "health" in results["a"] and results["b"] == SAME_AS_BEFORE


@pytest.mark.requirement("OJ-16244")
def test_the_status_route_reads_the_cap(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] the cap is not on the status route [then] agents cannot see it, [else stop]."""
    with rig(tmp_path, clean_env, Upstream(script=[])) as r:
        status = httpx.get(f"{r.engine}/api/v1/assistant/status").json()
    assert (status["step_cap"], status["step_cap_ceiling"]) == (MAX_TOOL_ROUNDS, STEP_CAP_CEILING)
