"""The chooser offers the built vocal handoff only for a ready, overlapping pair.

Single-line intent:
  - [if] both decks are ready with vocal overlap over 2 s [then] choose vocal_handoff, [else stop].
  - [if] a deck lacks ready stems [then] choose EQ and name that deck, [else stop].
  - [if] overlap is at or under 2 s [then] never choose stem_swap, [else stop].
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from apps.autodj.plan import parse_plan, stem_status_errors
from apps.autodj.profile import TrackProfile
from apps.autodj.propose import propose_transition
from apps.autodj.styles import STYLES
from apps.autodj.vocal_handoff import vocal_cue
from tests.autodj.fixtures import profile

pytestmark = pytest.mark.requirement("AUTODJ-16627")


def _profile(
    stable_id: str, *, bpm: float = 160.0, stems: bool | None = True, vocal_bars: tuple[int, ...]
) -> TrackProfile:
    """Build a synthetic profile with a manually supplied vocal map for chooser coverage."""
    base = profile(stable_id, bpm=bpm)
    # Synthetic sustained bass and vocal map: the real chooser reads analysis payloads.
    vocals = tuple(0.8 if bar in vocal_bars else 0.0 for bar in range(1, base.bars + 1))
    return replace(base, bar_bass=(1.0,) * base.bars, bar_vocals=vocals, stems_available=stems)


def _stem_rows(document: dict) -> list[dict]:
    return [row for row in document["proposals"] if row["style"] == "stem_swap"]


def _stem_value_at(events: list[dict[str, Any]], deck: int, bar: float) -> float | None:
    """Read the actual stem-vocal event value at a plan bar."""
    value: float | None = None
    for event in sorted(events, key=lambda row: row["at_bar"]):
        if event.get("deck") != deck or event["at_bar"] > bar:
            continue
        if "stem_vocals" in event.get("set", {}):
            value = event["set"]["stem_vocals"]
        elif "stem_vocals" in event.get("ramp", {}):
            ramp = event["ramp"]
            progress = min(1.0, (bar - event["at_bar"]) / event["over_bars"])
            target = ramp["stem_vocals"]
            value = target if value is None else value + (target - value) * progress
    return value


def test_ready_profiles_choose_vocal_handoff_and_pass_stem_validation() -> None:
    """[if] both decks have ready stems and 6 s overlap [then] top is vocal_handoff, [else stop]."""
    section = next(section for section in profile("section-source").sections if section.start_bar == 17)
    out = replace(_profile("chooser-out", vocal_bars=(25, 26, 27, 28)), sections=(section,))
    incoming = replace(_profile("chooser-in", vocal_bars=(25, 26, 27, 28)), sections=(section,))

    document = propose_transition(
        out,
        incoming,
        out_deck=1,
        in_deck=2,
        intent="smooth",
        around_bar=17,
        top=1,
    )

    top = document["proposals"][0]
    assert top["style"] == "stem_swap"
    assert STYLES["stem_swap"].params is not None
    assert STYLES["stem_swap"].params.stems == "vocal_handoff"
    plan = top["plan"]
    bars = plan["out"]["window"]["bars"]
    cue = vocal_cue(out, incoming, plan["out"]["window"]["start_bar"], plan["in"]["window"]["start_bar"], bars)
    assert cue.overlap_s == pytest.approx(6.0)
    assert top["validation"]["ok"] is True
    assert stem_status_errors(parse_plan(top["plan"]), out, incoming) == []
    assert cue.in_first_vocal_bar is not None
    one_beat_before = cue.in_first_vocal_bar - 0.25
    assert _stem_value_at(plan["events"], 1, one_beat_before) == pytest.approx(0.0)
    assert _stem_value_at(plan["events"], 1, one_beat_before - 1.0) == pytest.approx(1.0)
    assert _stem_value_at(plan["events"], 1, bars) == pytest.approx(1.0)
    assert all(
        event.get("deck") == 1
        for event in plan["events"]
        if "stem_vocals" in {**event.get("set", {}), **event.get("ramp", {})}
    )


@pytest.mark.parametrize(
    ("out_stems", "in_stems", "out_deck", "in_deck", "unready_deck"),
    [(True, False, 1, 2, 2), (False, True, 3, 4, 3), (True, None, 1, 2, 2)],
)
def test_unready_stems_keep_eq_fallback_and_name_the_deck(
    out_stems: bool | None, in_stems: bool | None, out_deck: int, in_deck: int, unready_deck: int
) -> None:
    """[if] a vocal handoff deck is not ready [then] EQ fallback names its deck, [else stop]."""
    section = next(section for section in profile("fallback-section").sections if section.start_bar == 17)
    out = replace(_profile("fallback-out", vocal_bars=(21, 22, 23, 24), stems=out_stems), sections=(section,))
    incoming = replace(
        _profile("fallback-in", vocal_bars=(21, 22, 23, 24), stems=in_stems), sections=(section,), transition_in_bar=17
    )

    document = propose_transition(
        out, incoming, out_deck=out_deck, in_deck=in_deck, intent="smooth", around_bar=17, min_out_bar=16
    )

    top = document["proposals"][0]
    assert top["style"] == "bass_swap_blend"
    assert f"stems not ready on deck {unready_deck}" in top["rationale"]
    assert f"stems not ready on deck {unready_deck}" in top["plan"]["rationale"]


@pytest.mark.parametrize(("bpm", "vocal_bars"), [(160.0, (25,)), (120.0, (25,))])
def test_short_and_boundary_overlap_never_offer_stem_swap(bpm: float, vocal_bars: tuple[int, ...]) -> None:
    """[if] overlap is at or below 2 s [then] stem_swap is absent from every proposal, [else stop]."""
    out = _profile("short-out", bpm=bpm, vocal_bars=vocal_bars)
    incoming = _profile("short-in", bpm=bpm, vocal_bars=vocal_bars)

    document = propose_transition(out, incoming, out_deck=1, in_deck=2, intent="smooth", around_bar=17, top=None)

    assert not _stem_rows(document)


def test_early_incoming_vocal_refuses_stem_wish_without_an_exception() -> None:
    """[if] the incoming vocal starts too soon [then] a stem wish is refused, [else stop]."""
    section = next(section for section in profile("early-section").sections if section.start_bar == 17)
    out = replace(_profile("early-out", vocal_bars=(17, 18, 19, 20)), sections=(section,))
    incoming = replace(_profile("early-in", vocal_bars=(17, 18, 19, 20)), sections=(section,), transition_in_bar=17)

    document = propose_transition(
        out,
        incoming,
        out_deck=1,
        in_deck=2,
        intent="smooth",
        around_bar=17,
        min_out_bar=16,
        want_style="stem_swap",
    )

    assert not _stem_rows(document)
    assert any("needs 5 beats" in row["reason"] for row in document["not_offered"] if row["style"] == "stem_swap")


def test_missing_vocal_maps_never_offer_a_stem_handoff() -> None:
    """[if] either vocal map is missing [then] no stem candidate is offered, [else stop]."""
    section = next(section for section in profile("missing-section").sections if section.start_bar == 17)
    out = replace(_profile("missing-out", vocal_bars=(25, 26, 27, 28)), sections=(section,), bar_vocals=None)
    incoming = replace(_profile("missing-in", vocal_bars=(25, 26, 27, 28)), sections=(section,))

    document = propose_transition(
        out,
        incoming,
        out_deck=1,
        in_deck=2,
        intent="smooth",
        around_bar=17,
        min_out_bar=16,
        want_style="stem_swap",
    )

    assert not _stem_rows(document)
    assert any("not over the 2s" in row["reason"] for row in document["not_offered"] if row["style"] == "stem_swap")
