"""A live plan for the page never carries the echo send or the dry gate the page cannot run (#9847, AUTOPLAY-16251).

[if] a live mirror is given and the plan uses fx_echo or fx_dry [then] validation refuses it naming #9847 [else stop]
[if] no live mirror is given (offline render, scoring) [then] the same plan is not refused for it [else stop]
[if] live proposals are asked for a pair [then] none of them is echo_out, and offline proposals still include it [else stop]
[if] the page's plan runner gains its echo send (FX_NOT_BUILT leaves agent-plan.ts) [then] this refusal must go too [else stop]
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from apps.autodj import plan as plan_module
from apps.autodj.plan import parse_plan, validate_plan
from apps.autodj.propose import propose_transition
from tests.autodj.fixtures import profile

REQ = "AUTOPLAY-16251"
AGENT_PLAN_TS = Path(__file__).resolve().parents[2] / "apps/webui/frontend/src/lib/rb/agent-plan.ts"

OUT, IN = profile("trk-out"), profile("trk-in", key="3B")


def _live() -> dict[str, Any]:
    deck1 = {"stable_id": "trk-out", "playing": True, "position": {"ms": OUT.time_of_bar(90) * 1000}}
    return {"master_deck": 1, "decks": {"1": deck1, "2": {"stable_id": "trk-in", "playing": False}}}


def _propose(live: dict[str, Any] | None) -> dict[str, Any]:
    return propose_transition(OUT, IN, out_deck=1, in_deck=2, intent="smooth", live=live, top=None)


def _echo_plan() -> Any:
    rows = [row for row in _propose(None)["proposals"] if row["style"] == "echo_out"]
    assert rows, "the offline pair must offer echo_out, or this test proves nothing"
    return parse_plan(rows[0]["plan"])


@pytest.mark.requirement(REQ)
def test_a_live_plan_with_the_echo_send_is_refused_naming_9847() -> None:
    """[if] a live plan carries the echo send [then] validation refuses it naming 9847, [else stop]."""
    errors = validate_plan(_echo_plan(), OUT, IN, live=_live()).errors
    assert any("#9847" in error for error in errors), (
        f"if a live echo plan validates then the page refuses it at schedule and the set stops, broken: {errors}"
    )


@pytest.mark.requirement(REQ)
def test_offline_the_echo_plan_is_not_refused_for_the_page() -> None:
    """[if] an echo plan is checked offline [then] it is not refused for the page, [else stop]."""
    errors = validate_plan(_echo_plan(), OUT, IN, live=None).errors
    assert not any("#9847" in error for error in errors), errors


@pytest.mark.requirement(REQ)
def test_live_proposals_never_offer_echo_out() -> None:
    """[if] the planner proposes for a live page [then] echo_out is never offered and something else is, [else stop]."""
    live_styles = {row["style"] for row in _propose(_live())["proposals"] if row.get("valid", True)}
    ranked = [row["style"] for row in _propose(_live())["proposals"]]
    assert "echo_out" not in ranked, f"if a live proposal is echo_out then the page refuses it, broken: {ranked}"
    assert live_styles, "the live pair must still offer something to play"


@pytest.mark.requirement(REQ)
def test_the_refusal_lives_exactly_as_long_as_the_page_cannot_run_fx() -> None:
    """[if] the page still marks fx_echo and fx_dry unbuilt [then] the planner withholds both, [else stop]."""
    source = AGENT_PLAN_TS.read_text(encoding="utf-8")
    assert "FX_NOT_BUILT" in source, (
        "the page now runs fx_echo and fx_dry: drop PAGE_UNBUILT_FX in apps/autodj/plan.py and this test"
    )
    assert {"fx_echo", "fx_dry"} <= plan_module.PAGE_UNBUILT_FX
