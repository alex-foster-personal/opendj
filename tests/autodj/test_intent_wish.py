"""AUTOPLAY-16291: a person's "16 bars, swap the bass" reaches the planner and wins when it can be played."""

from __future__ import annotations

import pytest

from apps.autodj.propose import propose_transition
from tests.autodj.fixtures import profile

REQ = "AUTOPLAY-16291"
OUT, IN = profile("trk-out"), profile("trk-in")


def _top(**wish: object) -> dict:
    return propose_transition(OUT, IN, out_deck=1, in_deck=2, top=6, **wish)


@pytest.mark.requirement(REQ)
def test_a_wished_style_and_length_rank_first() -> None:
    """[if] a person asks for bass_swap_blend over 24 bars [then] the top proposal is exactly that, [else stop]."""
    document = _top(want_style="bass_swap_blend", want_bars=24)
    top = document["proposals"][0]
    assert (top["style"], top["bars"]) == ("bass_swap_blend", 24), document["proposals"][:3]
    assert document["wish"] == {"style": "bass_swap_blend", "bars": 24, "met": True, "reason": None}


@pytest.mark.requirement(REQ)
def test_a_wished_length_alone_sets_every_blend_length() -> None:
    """[if] a person asks only for 16 bars [then] the top proposal blends over 16 bars, [else stop]."""
    top = _top(want_bars=16)["proposals"][0]
    assert top["bars"] == 16, top


@pytest.mark.requirement(REQ)
def test_no_wish_leaves_the_ranking_alone() -> None:
    """[if] nobody wishes anything [then] the proposals are what they were and no wish is reported, [else stop]."""
    plain = propose_transition(OUT, IN, out_deck=1, in_deck=2, top=6)
    assert [(p["style"], p["bars"]) for p in _top()["proposals"]] == [
        (p["style"], p["bars"]) for p in plain["proposals"]
    ]
    assert _top()["wish"] is None


@pytest.mark.requirement(REQ)
def test_an_unknown_style_is_refused() -> None:
    """[if] a wish names a style the planner does not have [then] it raises naming the known styles, [else stop]."""
    with pytest.raises(ValueError, match="unknown style"):
        _top(want_style="eq_dance")


@pytest.mark.requirement(REQ)
def test_a_wish_the_pair_cannot_play_says_why_and_keeps_the_best_plan() -> None:
    """[if] the wished style cannot play at that length [then] wish.met is false with a reason and the top plan stays, [else stop]."""
    plain_top = propose_transition(OUT, IN, out_deck=1, in_deck=2, top=6)["proposals"][0]
    document = _top(want_style="bass_swap_blend", want_bars=16)
    assert document["wish"]["met"] is False
    assert "16 bars" in document["wish"]["reason"]
    top = document["proposals"][0]
    assert (top["style"], top["bars"]) == (plain_top["style"], plain_top["bars"])
