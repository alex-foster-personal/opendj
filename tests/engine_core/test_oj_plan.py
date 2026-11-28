"""OJ's plan (OJ-16261): a checklist OJ keeps, and plan steps the set duty does when they fall due."""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import pytest

from apps.engine_core.assistant import duties as du
from apps.engine_core.assistant import plan as pl
from tests.engine_core.test_oj_duties import ALL, FAST_S, SimDeck, _duty, _start, _until, live

STEP = {"text": "Mute the vocals on track 1 at its drop", "command": "stem_mute 1 vocal true"}


@pytest.mark.requirement("OJ-16261")
def test_a_rewritten_plan_keeps_step_ids_and_refuses_a_bad_command(tmp_path: Path) -> None:
    """[if] ids change on every rewrite or a bad command is stored [then] ticks land on the wrong step, [else stop]."""
    first = pl.write_plan(tmp_path, "Vocal swaps", [{"text": "a"}, {"text": "b"}])
    assert [s["id"] for s in first["steps"]] == [1, 2]
    again = pl.write_plan(tmp_path, "Vocal swaps", [{"id": 2, "text": "b", "state": "done"}, {"text": "c"}])
    assert [(s["id"], s["state"]) for s in again["steps"]] == [(2, "done"), (3, "pending")]
    with pytest.raises(pl.PlanError):
        pl.write_plan(tmp_path, None, [{"text": "x", "command": "no_such_verb 1"}])
    assert pl.read_plan(tmp_path)["steps"] == again["steps"]


@pytest.mark.requirement("OJ-16261")
def test_a_step_falls_due_at_its_track_position_or_time() -> None:
    """[if] a step runs before its point or never at it [then] the swap misses the drop, [else stop]."""
    steps = [
        {"id": 1, "state": "pending", "command": "x", "due": {"track": "t-1", "at_ms": 60_000.0}},
        {"id": 2, "state": "pending", "command": "x", "due": {"at": "2026-11-18T19:00:00Z"}},
        {"id": 3, "state": "done", "command": "x", "due": {"at": "2026-11-18T19:00:00Z"}},
    ]
    assert [s["id"] for s in pl.due_steps(steps, {"t-1": 59_000.0}, "2026-11-18T18:59:59Z")] == []
    assert [s["id"] for s in pl.due_steps(steps, {"t-1": 60_000.0}, "2026-11-18T19:00:00Z")] == [1, 2]


@pytest.mark.requirement("OJ-16261")
@pytest.mark.parametrize(("ticked", "runs"), [(ALL, True), (["decks", "transitions"], False)])
def test_the_duty_does_a_due_step_under_the_approval_ticks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ticked: list[str], runs: bool
) -> None:
    """[if] a due step is skipped, or runs with Playback unticked [then] the plan lies or approvals are bypassed, [else stop]."""
    with live(tmp_path, monkeypatch, ticked) as (base, page):
        page.decks[1] = SimDeck("t-1", playing=True, position_ms=10_000)
        step = {**STEP, "due": {"track": "t-1", "at_ms": 5_000}}
        httpx.put(f"{base}/api/v1/assistant/plan", json={"title": "Swaps", "steps": [step]}).raise_for_status()
        duty = _start(base, current_id="t-1")
        if runs:
            _until(lambda: httpx.get(f"{base}/api/v1/assistant/plan").json()["steps"][0]["state"] == "done")
            assert "stem_mute" in page.kinds()
            assert any(e["kind"] == "step_done" for e in _duty(base, duty["id"])["events"])
        else:
            time.sleep(FAST_S * 6)
            assert httpx.get(f"{base}/api/v1/assistant/plan").json()["steps"][0]["state"] == "pending"
            assert "stem_mute" not in page.kinds()
        assert du.DUTIES.get(duty["id"]).model_calls == 0
