"""The bass-hit gate (D11), the outgoing body fade law (D12) and lull_then_drop (D13).

Pure: invented profiles from tests/autodj/fixtures, plans built by the real styles and proposer, replayed through the
plan simulator. Every test names what it predicts and fails loud when the law is broken either way.
"""

from __future__ import annotations

import math
from dataclasses import replace
from itertools import pairwise
from typing import Any

import pytest

from apps.autodj.compile import compile_plan
from apps.autodj.plan import SHAPES, PlanError, PlanEvent, _Replay, parse_plan, state_at, validate_plan
from apps.autodj.propose import (
    BASS_ENTRY_HOLD_BARS,
    incoming_bass_entry,
    phrase_snap_bar,
    place_hit,
    propose_transition,
)
from apps.autodj.styles import (
    CROSSOVER_MIN_BARS,
    DEFAULT_PRE_HIT_DB,
    FLAT,
    HIGHPASS_SWEEP,
    HIT_GATED,
    KILL,
    LOW_BAND_TARGET,
    PRE_HIT_LOW,
    STYLES,
    StyleParams,
    body_start,
    crossover_bars,
    default_hit_bar,
    exit_bar,
    hit_bounds,
    knob_amp,
    parametric_builder,
)
from apps.autodj.windows import MixWindow
from tests.autodj.fixtures import CHORUS, DOWN, INTRO, OUTRO, UP, profile

OUT_DECK, IN_DECK = 1, 2
GATED = sorted(name for name, s in STYLES.items() if s.available and s.hit == HIT_GATED)
# The three-band builder has its own successive-band law; every other available gated catalog style uses _gated_blend.
# #10154: center_cut cuts both decks on the hit (one full deck, no body fade, no low overlap), pinned on its own below.
CUT_GATED = ("center_cut",)
CAP_BOUNDED_GATED = [name for name in GATED if name not in ("three_band_fade", *CUT_GATED)]
# Three-band fade has explicit per-band power coverage below; these laws assume flat incoming mids. cut_in_fade_out
# holds the incoming at KILL until the hit (no pre-hit level), so the smash law below skips it; the swap laws cover it.
LEGACY_GATED = [name for name in GATED if name not in ("three_band_fade", "bass_phrase_swap", *CUT_GATED)]
#: An incoming track whose steady bass starts at its bar 33 (the chorus), after a bass-light intro and build.
LATE_DROP = (
    (INTRO, 16, 0.4, 0.2, False),
    (UP, 16, 0.6, 0.5, False),
    (CHORUS, 32, 1.0, 1.0, False),
    (OUTRO, 16, 0.4, 0.3, False),
)
#: An outgoing track that idles in a breakdown before its outro.
WITH_LULL = (
    (INTRO, 16, 0.4, 0.3, False),
    (CHORUS, 32, 1.0, 1.0, False),
    (DOWN, 16, 0.3, 0.1, False),
    (OUTRO, 16, 0.4, 0.8, False),
)


def _out_window(label: str = "outro", energy: float | None = 0.6, start: int = 49) -> MixWindow:
    return MixWindow("out", start, 16, label, energy, None, None, 0.5, "test")


def _plan_doc(name: str, bars: int, hit: float, in_start: int = 1) -> dict[str, Any]:
    return {
        "out": {"deck": OUT_DECK, "track": "trk-out", "window": {"start_bar": 80 - bars, "bars": bars}},
        "in": {"deck": IN_DECK, "track": "trk-in", "window": {"start_bar": in_start, "bars": bars}},
        "style": name,
        "events": STYLES[name].build(bars, OUT_DECK, IN_DECK, hit),
        "bass_entry": {"in_bar": 33, "entry_plan_bar": hit, "hit_plan_bar": hit, "note": "test"},
        "shape": "lull_then_drop" if name == "lull_then_drop" else None,
    }


def _gives_way(before: Any, now: Any) -> bool:
    return now.out_fader < before.out_fader - 1e-9 or now.out_low < before.out_low - 1e-9


# ----- D11: the incoming bass entry --------------------------------------------------------------------------------


@pytest.mark.requirement("AGENT-37")
def test_the_bass_entry_is_the_first_bar_of_a_steady_bassline_not_one_loud_bar() -> None:
    """[if] the incoming bass jumps for one bar, then settles later [then] the entry is the steady bar, [else stop]."""
    late = profile("trk-in", arrangement=LATE_DROP)
    assert incoming_bass_entry(late, 1) == 33, "if the entry is not the chorus then the threshold moved"
    series = list(late.bar_bass or ())
    series[19] = max(series)  # one loud bar in the build
    spiked = replace(late, bar_bass=tuple(series))
    assert incoming_bass_entry(spiked, 1) == 33, (
        f"if one loud bar counts then the hold rule ({BASS_ENTRY_HOLD_BARS} bars) is gone"
    )
    assert incoming_bass_entry(late, 40) == 40, "if a window inside the bassline gets a later entry then from_bar broke"
    gone = tuple(1.0 if b < 8 else 0.1 for b in range(len(series)))  # the bassline ends before bar 20
    assert incoming_bass_entry(replace(late, bar_bass=gone), 20) is None


@pytest.mark.requirement("AGENT-37")
@pytest.mark.requirement("AGENT-9355")
def test_a_long_silent_run_then_bass_enters_on_the_first_bass_bars() -> None:
    """[if] bar_bass is 120 silent bars then 8 full ones [then] the entry is bar 121, [else stop]."""
    late = profile(
        "trk-in",
        arrangement=((INTRO, 120, 0.4, 0.0, False), (CHORUS, 8, 1.0, 1.0, False)),
    )
    assert incoming_bass_entry(late, 1) == 121


@pytest.mark.requirement("AGENT-37")
@pytest.mark.requirement("AGENT-9355")
@pytest.mark.requirement("AUTODJ-16700")
def test_an_all_zero_bass_series_has_no_entry() -> None:
    """[if] bar_bass is all zeros [then] incoming_bass_entry returns None, [else stop]."""
    silent = profile("trk-in", arrangement=((INTRO, 64, 0.4, 0.0, False),))
    assert incoming_bass_entry(silent, 1) is None
    refused = place_hit(STYLES["bass_swap_blend"], _out_window(), silent, 1, 16)
    assert refused.refused is not None and "nonpositive bass evidence" in refused.refused


# ----- D11: every style gives way only after the hit ---------------------------------------------------------------


@pytest.mark.requirement("AGENT-37")
@pytest.mark.parametrize("name", GATED)
def test_no_gated_style_touches_the_outgoing_deck_before_the_hit(name: str) -> None:
    """[if] a gated blend is built with its hit anywhere in bounds [then] no outgoing fader or low moves before it, [else stop]."""
    style = STYLES[name]
    bars = style.default_bars
    low, high = hit_bounds(bars, style.min_body_fade_bars)
    for hit in sorted({low, high, (low + high) / 2}):
        plan = parse_plan(_plan_doc(name, bars, hit))
        # A stem style (stem_swap, #15599) is refused on decks without ready stems; give it decks that have them.
        ready = style.params is not None and style.params.stems is not None
        out_p, in_p = profile("trk-out", arrangement=WITH_LULL), profile("trk-in")
        if ready:
            out_p, in_p = replace(out_p, stems_available=True), replace(in_p, stems_available=True)
        assert validate_plan(plan, out_p, in_p).errors == [], name
        previous = state_at(plan, 0.0, bar=0)
        for step in range(1, int(hit * 16)):
            now = state_at(plan, step / 16, bar=math.floor(step / 16))
            assert not _gives_way(previous, now), f"{name}: the outgoing gives way at bar {step / 16} before hit {hit}"
            previous = now
        crossed = (
            math.floor(hit + (bars - hit) / 4 + 0.5) + 0.5
            if name == "three_band_fade"
            else hit + crossover_bars(bars - hit)
        )
        after = state_at(plan, crossed, bar=math.floor(crossed))
        if name in CUT_GATED:
            # A cut: the incoming lows land flat on the hit and the outgoing fader is cut (its lows untouched).
            assert after.in_low == pytest.approx(FLAT), f"{name}: the incoming lows are not in after {hit}"
            assert after.out_fader == KILL, f"{name}: the outgoing is not cut after {hit}"
            continue
        if name == "three_band_fade":
            assert after.in_low == pytest.approx(FLAT), f"{name}: no bass crossover after {hit}"
        else:
            assert KILL < after.in_low < FLAT, f"{name}: no capped bass crossover after {hit}"
        assert after.out_low < FLAT, f"{name}: no bass crossover after {hit}"


@pytest.mark.requirement("AGENT-37")
def test_validation_refuses_an_outgoing_move_before_the_recorded_hit_and_allows_it_on_the_hit() -> None:
    """[if] an outgoing low kill lands one bar before the plan's hit [then] validation refuses it, [else stop]."""
    document = _plan_doc("bass_swap_blend", 16, 8.0)
    early = {"at_bar": 7.0, "deck": OUT_DECK, "set": {"eq_low": 0.0}}
    refused = validate_plan(
        parse_plan(document | {"events": [*document["events"], early]}), profile("trk-out"), profile("trk-in")
    )
    assert any("before the incoming bass lands at bar 8 (D11)" in error for error in refused.errors)
    on_hit = {"at_bar": 8.0, "deck": OUT_DECK, "set": {"eq_low": 0.0}}
    allowed = validate_plan(
        parse_plan(document | {"events": [*document["events"], on_hit]}), profile("trk-out"), profile("trk-in")
    )
    assert not any("D11" in error for error in allowed.errors), (
        "if a move ON the hit is refused then the gate overshoots"
    )


# ----- D12: the body fade -------------------------------------------------------------------------------------------


@pytest.mark.requirement("AGENT-41")
@pytest.mark.parametrize("name", [name for name in LEGACY_GATED if name != "cut_in_fade_out"])
def test_the_incoming_smashes_in_while_the_outgoing_fades_long_inside_one_deck_of_lows(name: str) -> None:
    """[if] a gated blend's hit lands late [then] the incoming smashes in inside one deck of lows, [else stop].

    The incoming is at unity by the dominance switch, the outgoing body fade stays long, and the low band never sums
    above one deck.

    r5: the long late fade is the outgoing's; the incoming's entry is the hit. Low band: correlated kicks sum in
    amplitude, so fader_out * low_out + fader_in * low_in <= 1 on the knob law."""
    from apps.autodj.styles import knob_amp

    style = STYLES[name]
    bars = style.default_bars
    _low, hit = hit_bounds(bars, style.min_body_fade_bars)
    plan = parse_plan(_plan_doc(name, bars, hit))
    pre = state_at(plan, hit - 1 / 64, bar=math.floor(hit - 1 / 64)).in_fader
    assert pre == pytest.approx(10 ** (-6 / 20), abs=2e-2)
    # The swap styles switch a bar after the hit; stem_swap's volume lane is a crossfade (#15599).
    swap = "swap" in name and name != "stem_swap"
    switch = hit + (crossover_bars(bars - hit) if not swap else 1.0)
    # Round 20: the crossover trim (at most 2 dB) is released as the outgoing low leaves its hold, within a bar.
    at_switch = state_at(plan, switch + 1.0, bar=math.floor(switch + 1.0))
    # r7: unity less the headroom trim, which is under 1 dB once the outgoing mids have given way to -6 dB.
    assert at_switch.in_fader >= 0.89, f"{name}: the incoming is not at full (less headroom) by the dominance switch"
    still_up = [
        s / 16
        for s in range(int(hit * 16), bars * 16)
        if state_at(plan, s / 16, bar=math.floor(s / 16)).out_fader > 1e-3
    ]
    min_audible = style.min_body_fade_bars - 1 / 16 - 1e-9
    if style.params is not None and style.params.fade_shape == "smooth":
        min_audible -= 1 / 16  # S-curve + linear ramp replay: audible tail ends one step sooner than equal_power.
    assert still_up[-1] - hit >= min_audible, f"{name}: body fade shorter than its minimum"
    worst = 0.0
    for s in range(int(hit * 32), bars * 32 - 1):
        row = state_at(plan, s / 32, bar=math.floor(s / 32))
        assert row.in_fader >= pre - 1e-6, f"{name}: the incoming dips below its pre-hit level at {s / 32}"
        # Inside the crossover the maintainer's knob positions stand (r7); the outgoing LO then leaves its 1/3 hold within half
        # a bar.
        if s / 32 >= switch:
            worst = max(worst, row.out_fader * knob_amp(row.out_low) + row.in_fader * knob_amp(row.in_low))
    assert worst <= LOW_BAND_TARGET + 1e-6, f"{name}: the low band sums to {worst:.3f} of one deck"
    # Control: the outgoing is still audible past the switch (the fade is long, not a second cut).
    assert state_at(plan, switch + 1, bar=math.floor(switch + 1)).out_fader > 0.3


# ----- the proposer places the hit ---------------------------------------------------------------------------------


@pytest.mark.requirement("AGENT-37")
def test_a_late_bass_entry_moves_the_in_window_and_says_so() -> None:
    """[if] the incoming bass enters after the latest allowed hit [then] the in-window moves there and says so, [else stop]."""
    late = profile("trk-in", arrangement=LATE_DROP)
    placed = place_hit(STYLES["bass_swap_blend"], _out_window(), late, 1, 16)
    assert placed.refused is None and placed.hit_bar == 8.0
    assert placed.in_start_bar == 33 - 8 and "moved from bar 1" in placed.note
    assert placed.entry is not None
    assert placed.entry == {"in_bar": 33, "entry_plan_bar": 8.0, "hit_plan_bar": 8.0, "note": placed.entry["note"]}
    # Control: a window already inside the bassline keeps its start, holding the incoming lows to the default hit.
    inside = place_hit(STYLES["bass_swap_blend"], _out_window(), late, 33, 16)
    assert inside.entry is not None
    assert inside.in_start_bar == 33 and inside.hit_bar == 8.0 and inside.entry["entry_plan_bar"] == 0.0


@pytest.mark.requirement("AGENT-37")
def test_a_bass_that_never_lands_or_a_missing_series_is_said_never_guessed() -> None:
    """[if] bass never lands or is missing [then] placement refuses with its reason, [else stop]."""
    flat = profile("trk-in", arrangement=((INTRO, 64, 0.4, 0.2, False),))
    gone = replace(flat, bar_bass=tuple(1.0 if b < 8 else 0.1 for b in range(64)))  # the bassline ends at bar 8
    refused = place_hit(STYLES["bass_swap_blend"], _out_window(), gone, 20, 16)
    assert refused.refused is not None and "never lands" in refused.refused
    missing = place_hit(STYLES["bass_swap_blend"], _out_window(), replace(flat, bar_bass=None), 1, 16)
    assert missing.refused is not None and "missing" in missing.refused
    assert missing.entry is None


def _bar_bass_from(first_bar: int, length: int = 64) -> tuple[float, ...]:
    return tuple(0.2 if bar < first_bar else 1.0 for bar in range(1, length + 1))


@pytest.mark.requirement("AGENT-37")
@pytest.mark.parametrize("name", sorted(name for name, style in STYLES.items() if style.available))
@pytest.mark.parametrize(
    ("series", "reason"),
    [(None, "missing"), ((), "empty"), ((0.0,) * 80, "nonpositive"), ((-1.0,) * 80, "nonpositive")],
)
@pytest.mark.requirement("AUTODJ-16700")
def test_every_hit_kind_refuses_without_positive_bass_evidence(
    name: str, series: tuple[float, ...] | None, reason: str
) -> None:
    """[if] bass evidence is absent or nonpositive [then] every style refuses, [else stop]."""
    incoming = replace(profile("trk-in", arrangement=LATE_DROP), bar_bass=series)
    style = STYLES[name]
    placed = place_hit(style, _out_window("breakdown", 0.3), incoming, 1, style.default_bars)
    assert placed.refused is not None and reason in placed.refused, name
    assert placed.entry is None


@pytest.mark.requirement("AGENT-37")
@pytest.mark.parametrize("name", ["bass_swap_blend", "lull_then_drop", "dissolve"])
@pytest.mark.parametrize("fold", [1.0, 2.0])
@pytest.mark.requirement("AUTODJ-16700")
def test_entry_one_plan_bar_after_handover_never_swaps_early(name: str, fold: float) -> None:
    """[if] bass enters one bar after handover [then] relocate safely or refuse, [else stop]."""
    bars = 16
    entry = int((bars + 1) * fold) + 1
    incoming = replace(profile("trk-in", arrangement=LATE_DROP), bar_bass=_bar_bass_from(entry, 80))
    placed = place_hit(STYLES[name], _out_window("breakdown", 0.3), incoming, 1, bars, fold)
    if placed.refused is not None:
        assert placed.entry is None
        return
    actual_entry = (entry - placed.in_start_bar) / fold
    assert 0 <= actual_entry <= placed.hit_bar <= bars
    assert placed.in_start_bar != 1
    plan = parse_plan(_plan_doc(name, bars, placed.hit_bar, placed.in_start_bar) | {"bass_entry": placed.entry})
    for step in range(math.ceil(actual_entry * 16)):
        row = state_at(plan, step / 16, bar=step // 16)
        assert row.out_low == FLAT and row.out_fader == 1.0


@pytest.mark.requirement("AGENT-37")
@pytest.mark.parametrize("fold", [0.5, 1.0, 2.0])
@pytest.mark.requirement("AUTODJ-16700")
def test_end_swap_requires_a_real_runup_and_keeps_an_exact_handover(fold: float) -> None:
    """[if] an end swap lacks run-up [then] refuse; an exact handover survives, [else stop]."""
    bars = 16
    base = profile("trk-in", arrangement=LATE_DROP)
    style = STYLES["lull_then_drop"]
    early = replace(base, bar_bass=_bar_bass_from(4, 80))
    refused = place_hit(style, _out_window("breakdown", 0.3), early, 1, bars, fold)
    assert refused.refused is not None and "run-up" in refused.refused
    entry = int(bars * fold) + 1
    timely = replace(base, bar_bass=_bar_bass_from(entry, 80))
    placed = place_hit(style, _out_window("breakdown", 0.3), timely, 1, bars, fold)
    assert placed.refused is None and placed.entry is not None
    actual_entry = (entry - placed.in_start_bar) / fold
    assert actual_entry == placed.hit_bar == bars
    plan = parse_plan(_plan_doc(style.name, bars, placed.hit_bar) | {"bass_entry": placed.entry})
    for step in range(bars * 16):
        row = state_at(plan, step / 16, bar=step // 16)
        assert row.out_low == FLAT and row.out_fader == 1.0
    assert state_at(plan, bars, bar=bars).in_fader == 1.0


@pytest.mark.requirement("AUTODJ-11838")
def test_phrase_swap_lands_on_the_incoming_four_bar_boundary_not_center() -> None:
    """[if] incoming bass is steady from bar 12 [then] phrase hits that boundary not center, [else stop]."""
    flat = profile("trk-in", arrangement=((INTRO, 64, 0.4, 0.2, False),))
    incoming = replace(flat, bar_bass=_bar_bass_from(12))
    assert incoming_bass_entry(incoming, 1) == 12
    placed = place_hit(STYLES["bass_phrase_swap"], _out_window(), incoming, 1, 32)
    assert placed.refused is None and placed.entry is not None
    center = default_hit_bar("overlap", 32, STYLES["bass_phrase_swap"].min_body_fade_bars)
    assert placed.hit_bar == 11.0 and placed.hit_bar != center
    assert placed.entry["hit_plan_bar"] == 11.0


@pytest.mark.requirement("AUTODJ-11838")
def test_phrase_swap_snaps_entry_bar_ten_to_the_next_four_bar_boundary() -> None:
    """[if] bass entry is bar 10 [then] phrase snap is bar 12 on the plan, [else stop]."""
    assert phrase_snap_bar(10) == 12
    flat = profile("trk-in", arrangement=((INTRO, 64, 0.4, 0.2, False),))
    incoming = replace(flat, bar_bass=_bar_bass_from(10))
    placed = place_hit(STYLES["bass_phrase_swap"], _out_window(), incoming, 1, 32)
    assert placed.refused is None and placed.entry is not None
    assert placed.entry["in_bar"] == 10 and placed.hit_bar == 11.0
    assert "4-bar boundary" in placed.note


@pytest.mark.requirement("AUTODJ-11838")
def test_phrase_swap_refuses_a_missing_bar_bass_series() -> None:
    """[if] bar_bass is missing [then] phrase refuses, never default_hit_bar, [else stop]."""
    flat = profile("trk-in", arrangement=((INTRO, 64, 0.4, 0.2, False),))
    placed = place_hit(STYLES["bass_phrase_swap"], _out_window(), replace(flat, bar_bass=None), 1, 32)
    assert placed.refused is not None and "phrase swap cannot be placed" in placed.refused
    assert placed.entry is None


@pytest.mark.requirement("AUTODJ-11838")
@pytest.mark.requirement("AUTODJ-16700")
def test_center_swap_refuses_when_bar_bass_is_missing() -> None:
    """[if] center swap has no bar_bass [then] it refuses without a midpoint fallback, [else stop]."""
    flat = profile("trk-in", arrangement=((INTRO, 64, 0.4, 0.2, False),))
    missing = replace(flat, bar_bass=None)
    bars = 16
    style = STYLES["bass_swap_blend"]
    placed = place_hit(style, _out_window(), missing, 1, bars)
    assert placed.refused is not None and "missing" in placed.refused
    assert placed.entry is None
    phrase = place_hit(STYLES["bass_phrase_swap"], _out_window(), missing, 1, bars)
    assert phrase.refused is not None and "phrase swap cannot be placed" in phrase.refused
    assert phrase.entry is None


@pytest.mark.requirement("AGENT-37")
def test_a_cut_enters_on_the_incoming_bass() -> None:
    """[if] a cut's in-window starts before the incoming bass [then] it moves onto the entry, [else stop]."""
    placed = place_hit(STYLES["cut"], _out_window(), profile("trk-in", arrangement=LATE_DROP), 1, 1)
    assert placed.in_start_bar == 33 and placed.hit_bar == 0.0


@pytest.mark.requirement("FXTRANS-9850")
def test_echo_out_enters_on_the_incoming_bass_at_its_exit_bar() -> None:
    """[if] echo_out places its hit [then] the incoming starts on its bass at exit bar E, [else stop]."""
    placed = place_hit(STYLES["echo_out"], _out_window(), profile("trk-in", arrangement=LATE_DROP), 1, 3)
    assert placed.in_start_bar == 33
    assert placed.hit_bar == exit_bar(3)
    assert placed.entry is not None
    assert placed.entry["entry_plan_bar"] == placed.entry["hit_plan_bar"] == 2.0
    with pytest.raises(ValueError, match="exit bar"):
        STYLES["echo_out"].build(3, OUT_DECK, IN_DECK, 0.0)


@pytest.mark.requirement("AGENT-37")
def test_every_proposal_records_its_bass_entry_and_refusals_are_listed() -> None:
    """[if] the proposer runs [then] every plan carries bass_entry and every skipped window says why, [else stop]."""
    result = propose_transition(
        profile("trk-out", arrangement=WITH_LULL),
        profile("trk-in", arrangement=LATE_DROP),
        out_deck=1,
        in_deck=2,
        top=None,
    )
    assert result["proposals"], "if nothing is proposed then the gate refuses too much"
    for proposal in result["proposals"]:
        plan = proposal["plan"]
        assert plan["bass_entry"] is not None and plan["bass_entry"]["hit_plan_bar"] is not None, plan["style"]
    assert all(row["reason"] for row in result["not_offered"])


# ----- D13: lull_then_drop ------------------------------------------------------------------------------------------


@pytest.mark.requirement("AGENT-39")
def test_lull_then_drop_is_offered_on_a_lull_and_lands_the_drop_on_the_handover() -> None:
    """[if] the outgoing window is a breakdown with a drop in reach [then] lull_then_drop is offered and smashes, [else stop].

    Offered with its shape set; the outgoing is untouched to the handover and the incoming is at full on it."""
    result = propose_transition(
        profile("trk-out", arrangement=WITH_LULL),
        profile("trk-in", arrangement=LATE_DROP),
        out_deck=1,
        in_deck=2,
        top=None,
    )
    lulls = [p["plan"] for p in result["proposals"] if p["plan"]["style"] == "lull_then_drop"]
    assert lulls, "if no lull_then_drop is offered on a breakdown then D13 is unreachable"
    plan = parse_plan(lulls[0])
    assert plan.shape == "lull_then_drop" and plan.bass_entry is not None
    assert plan.bass_entry.hit_plan_bar == plan.bars and plan.bass_entry.in_bar == 33
    for step in range(plan.bars * 16):
        row = state_at(plan, step / 16, bar=math.floor(step / 16))
        assert row.out_fader == 1.0 and row.out_low == FLAT, f"the outgoing gives way at {step / 16} before the drop"
        assert row.in_low == 0.0
    assert state_at(plan, plan.bars, bar=plan.bars).in_fader == 1.0


@pytest.mark.requirement("AGENT-39")
def test_lull_then_drop_is_refused_without_a_lull_and_a_plan_never_implies_its_shape() -> None:
    """[if] there is no lull, or a plan's shape and style disagree [then] it is refused either way, [else stop]."""
    placed = place_hit(
        STYLES["lull_then_drop"], _out_window("outro", 0.9), profile("trk-in", arrangement=LATE_DROP), 1, 16
    )
    assert placed.refused is not None and "not a lull" in placed.refused
    assert (
        place_hit(
            STYLES["lull_then_drop"], _out_window("breakdown", 0.3), profile("trk-in", arrangement=LATE_DROP), 1, 16
        ).refused
        is None
    )
    out, inc = profile("trk-out", arrangement=WITH_LULL), profile("trk-in", arrangement=LATE_DROP)
    implied = _plan_doc("lull_then_drop", 16, 16.0) | {"shape": None}
    assert any("carries shape" in e for e in validate_plan(parse_plan(implied), out, inc).errors)
    claimed = _plan_doc("bass_swap_blend", 16, 8.0) | {"shape": "lull_then_drop"}
    assert any("carries shape" in e for e in validate_plan(parse_plan(claimed), out, inc).errors)
    with pytest.raises(PlanError, match="shape must be one of"):
        parse_plan(_plan_doc("bass_swap_blend", 16, 8.0) | {"shape": "surprise"})
    assert {"lull_then_drop"} == SHAPES


@pytest.mark.requirement("AGENT-37")
def test_bass_entry_and_shape_survive_the_plan_round_trip() -> None:
    """[if] a plan with bass_entry and shape is serialized and parsed [then] both come back equal, [else stop]."""
    plan = parse_plan(_plan_doc("lull_then_drop", 16, 16.0))
    again = parse_plan(plan.to_json())
    assert again.bass_entry == plan.bass_entry and again.shape == "lull_then_drop"


# ----- review findings on #7818 ------------------------------------------------------------------------------------


@pytest.mark.requirement("AGENT-37")
def test_a_delayed_hit_waits_for_bass_that_is_still_playing() -> None:
    """[if] a short early bass run has ended by the style's own hit [then] the hit moves to the bass that returns, [else stop].

    Codex #7818: four strong bars, twelve light, then a steady bassline; the hit must not open into the light stretch."""
    base = profile("trk-in", arrangement=LATE_DROP)
    series = tuple(1.0 if b < 4 or b >= 16 else 0.2 for b in range(len(base.bar_bass or ())))
    early_run = replace(base, bar_bass=series)
    placed = place_hit(STYLES["bass_swap_blend"], _out_window(), early_run, 1, 16)
    assert placed.refused is None and placed.entry is not None
    assert placed.entry["in_bar"] == 17, (
        "if the entry stays at bar 1 then the hit opens the lows into a bass-light stretch"
    )
    assert placed.in_start_bar + math.floor(placed.hit_bar) >= 17


@pytest.mark.requirement("AGENT-37")
def test_a_folded_beat_sync_lands_the_hit_on_a_fractional_plan_bar() -> None:
    """[if] Beat Sync folds two bars per plan bar on an odd entry bar [then] the hit is the exact half bar, [else stop].

    Codex #7809: rounding up held the lows through the drop's first bar."""
    late = profile("trk-in", arrangement=LATE_DROP)
    placed = place_hit(STYLES["bass_swap_blend"], _out_window(), late, 18, 16, fold=2.0)
    assert placed.entry is not None and placed.entry["entry_plan_bar"] == pytest.approx(7.5)
    assert placed.hit_bar == pytest.approx(8.0)  # the overlap lane's default, already past the entry
    gated = place_hit(STYLES["crossfade"], _out_window(), late, 18, 16, fold=2.0)
    assert gated.hit_bar == pytest.approx(7.5), (
        "if the hit rounds to a whole bar then the drop's first bar loses its lows"
    )


@pytest.mark.requirement("AGENT-37")
def test_a_moved_window_is_scored_as_the_section_it_lands_on_and_never_duplicated() -> None:
    """[if] the in-window moves to the bass entry [then] its label is re-read there and no two plans share one entry, [else stop]."""
    from apps.autodj.windows import window_at

    late = profile("trk-in", arrangement=LATE_DROP)
    result = propose_transition(profile("trk-out", arrangement=WITH_LULL), late, out_deck=1, in_deck=2, top=None)
    keys = [
        (p["plan"]["style"], p["bars"], p["plan"]["out"]["window"]["start_bar"], p["plan"]["in"]["window"]["start_bar"])
        for p in result["proposals"]
    ]
    assert len(keys) == len(set(keys)), "if two plans share one entered window then dedupe keys on the scored bar"
    moved = [p for p in result["proposals"] if "in-window moved" in p["rationale"]]
    assert moved, "if no window moves on a late drop then the case is not exercised"
    for p in moved:
        start = p["plan"]["in"]["window"]["start_bar"]
        assert f"enter at bar {start} ({window_at(late, 'in', start).label})" in p["rationale"]


@pytest.mark.requirement("AGENT-39")
def test_lull_then_drop_fits_inside_the_outgoing_lull_or_is_refused() -> None:
    """[if] the outgoing breakdown is shorter than the overlap [then] lull_then_drop shrinks to it or is refused, [else stop].

    Codex #7818: an 8-bar breakdown before a chorus let the outgoing drop land before the incoming one."""
    short_lull = (
        (INTRO, 16, 0.4, 0.3, False),
        (CHORUS, 32, 1.0, 1.0, False),
        (DOWN, 8, 0.3, 0.1, False),
        (CHORUS, 16, 1.0, 1.0, False),
        (OUTRO, 8, 0.4, 0.8, False),
    )
    out = profile("trk-out", arrangement=short_lull)
    result = propose_transition(out, profile("trk-in", arrangement=LATE_DROP), out_deck=1, in_deck=2, top=None)
    for p in result["proposals"]:
        if p["plan"]["style"] != "lull_then_drop":
            continue
        start, bars = p["plan"]["out"]["window"]["start_bar"], p["plan"]["out"]["window"]["bars"]
        assert start + bars <= 57, (
            f"if the lull plan runs past the breakdown's end (bar 57) then the outgoing drops first: {start}+{bars}"
        )
    tiny = (
        (INTRO, 16, 0.4, 0.3, False),
        (CHORUS, 32, 1.0, 1.0, False),
        (DOWN, 4, 0.3, 0.1, False),
        (CHORUS, 28, 1.0, 1.0, False),
    )
    refused = propose_transition(
        profile("trk-out", arrangement=tiny), profile("trk-in", arrangement=LATE_DROP), out_deck=1, in_deck=2, top=None
    )
    assert not any(p["plan"]["style"] == "lull_then_drop" for p in refused["proposals"])
    assert any("lull" in row["reason"] and row["style"] == "lull_then_drop" for row in refused["not_offered"])


@pytest.mark.requirement("AGENT-39")
def test_a_folded_lull_lands_the_drop_exactly_on_the_handover() -> None:
    """[if] Beat Sync folds half an incoming bar per plan bar [then] a lull plan's drop is exactly on its handover, [else stop].

    Codex #7818: a 9-bar overlap under a 0.5 fold put the drop one plan bar before the smash."""
    late = profile("trk-in", arrangement=LATE_DROP)
    odd = place_hit(STYLES["lull_then_drop"], _out_window("breakdown", 0.3), late, 1, 9, fold=0.5)
    assert odd.refused is not None and "fold" in odd.refused
    even = place_hit(STYLES["lull_then_drop"], _out_window("breakdown", 0.3), late, 1, 8, fold=0.5)
    assert even.refused is None and even.entry is not None
    assert even.entry["entry_plan_bar"] == even.hit_bar == 8.0


# ----- D14: the low crossover (the maintainer's 1/3-turn rule) -----------------------------------------------------------------
#: Styles whose point is a killed or filtered entry keep the incoming lows killed before the hit.
KILLED_ENTRY = {"filter_sweep", "melt", "rise", "wave"}
#: Styles that swap the lows ON the hit instead of crossing them over (D14: a first-class choice, not the default).
SWAPS = {"bass_swap_blend", "cut_in_fade_out"}
CROSSOVERS = sorted(set(LEGACY_GATED) - SWAPS)


# ----- #11564: gated blends enforce conserving fade laws from the hit ---------------------------------------------


@pytest.mark.requirement("AGENT-14994")
def test_a_linear_fade_shape_is_refused_on_a_gated_parametric_blend() -> None:
    """[if] a gated blend is built with fade_shape linear and default -6 dB pre-hit [then] it is refused, [else stop]."""
    params = StyleParams(volume="crossfade", fade_shape="linear", pre_hit_db=DEFAULT_PRE_HIT_DB)
    with pytest.raises(ValueError, match="gated blends"):
        parametric_builder(params)(16, OUT_DECK, IN_DECK, 8.0)


@pytest.mark.requirement("AGENT-14994")
def test_linear_fade_shape_is_refused_on_three_band_fade() -> None:
    """[if] three_band_fade is built with fade_shape linear [then] it is refused, [else stop]."""
    from apps.autodj.styles import _three_band_builder

    params = StyleParams(volume="overlap", fade_shape="linear")
    with pytest.raises(ValueError, match="gated blends"):
        _three_band_builder(params)(16, OUT_DECK, IN_DECK, 8.0)


@pytest.mark.requirement("AGENT-14994")
def test_linear_body_start_on_the_hit_would_exceed_one_deck() -> None:
    """[if] on the hit of a gated blend the two faders' power sums above one full deck [then] it fails, [else stop]."""
    pre = 10 ** (DEFAULT_PRE_HIT_DB / 20.0)
    assert body_start("linear", pre) == pytest.approx(1.0)
    assert pre**2 + body_start("linear", pre) ** 2 > 1.2


@pytest.mark.requirement("AGENT-14994")
@pytest.mark.parametrize("shape", ["equal_power", "smooth", "dipped"])
def test_conserving_fade_laws_keep_hit_fader_power_within_one_deck(shape: str) -> None:
    """[if] a gated blend uses equal_power smooth or dipped [then] body_start keeps fader power within one deck, [else stop]."""
    pre = 10 ** (DEFAULT_PRE_HIT_DB / 20.0)
    assert body_start(shape, pre) ** 2 + pre**2 <= 1.0 + 0.03


@pytest.mark.requirement("AGENT-14994")
@pytest.mark.parametrize("name", CROSSOVERS)
def test_crossover_gated_styles_start_the_outgoing_body_on_the_hit_curve(name: str) -> None:
    """[if] a crossover gated blend reaches its hit [then] the outgoing fader is on the conserving curve not unity, [else stop]."""
    style = STYLES[name]
    bars = style.default_bars
    low, high = hit_bounds(bars, style.min_body_fade_bars)
    hit = (low + high) / 2
    plan = parse_plan(_plan_doc(name, bars, hit))
    row = state_at(plan, hit, bar=math.floor(hit))
    pre = 10 ** (DEFAULT_PRE_HIT_DB / 20.0)
    shape = style.params.fade_shape if style.params is not None else "equal_power"
    assert row.out_fader == pytest.approx(body_start(shape, pre), abs=0.02)
    assert row.in_fader**2 + row.out_fader**2 <= 1.0 + 0.03


@pytest.mark.requirement("AGENT-14994")
def test_no_gated_catalog_style_ships_linear_fade_shape() -> None:
    """[if] a gated catalog style still ships params.fade_shape as linear [then] it fails, [else stop]."""
    linear_gated = [
        name
        for name, style in STYLES.items()
        if style.available
        and style.hit == HIT_GATED
        and style.params is not None
        and style.params.fade_shape == "linear"
    ]
    assert linear_gated == [], f"gated styles still ship linear: {linear_gated}"


def _low_db(knob: float) -> float:
    """The EQ law: 0.5 flat, 0 = -26 dB, linear in dB below flat."""
    return -26.0 * (FLAT - min(knob, FLAT)) / FLAT


@pytest.mark.requirement("AUTODJ-12806")
@pytest.mark.parametrize(
    ("filter_move", "expected"),
    [("lp_in_hp_out", KILL), ("lp_both", KILL), ("hp_both", KILL), ("hp_out", PRE_HIT_LOW), (None, PRE_HIT_LOW)],
)
@pytest.mark.parametrize(("out_deck", "in_deck"), [(1, 2), (2, 1)])
@pytest.mark.parametrize("hit_fraction", [0.0, 0.5, 1.0])
def test_incoming_filter_holds_its_low_park_until_the_hit(
    filter_move: str | None, expected: float, out_deck: int, in_deck: int, hit_fraction: float
) -> None:
    """[if] an incoming filter opens [then] lows stay killed until the hit, [else stop]."""
    bars = 16
    params = StyleParams(volume="crossfade", filter=filter_move)
    low, high = hit_bounds(bars, params.min_body_fade_bars)
    hit = low + hit_fraction * (high - low)
    document = _plan_doc("crossfade", bars, hit)
    document["out"]["deck"], document["in"]["deck"] = out_deck, in_deck
    document["events"] = parametric_builder(params)(bars, out_deck, in_deck, hit)
    plan = parse_plan(document)
    for position in [*(step / 16 for step in range(math.ceil(hit * 16))), hit - 1 / 64]:
        assert state_at(plan, position, bar=math.floor(position)).in_low == pytest.approx(expected)
    assert not [
        event for event in plan.events if event.deck == in_deck and event.name == "eq_low" and 0 < event.at_bar < hit
    ]
    assert state_at(plan, hit, bar=math.floor(hit)).in_low > KILL
    opened = hit + crossover_bars(bars - hit)
    assert KILL < state_at(plan, opened, bar=math.floor(opened)).in_low < FLAT
    assert state_at(plan, bars, bar=bars).in_low == pytest.approx(FLAT)


@pytest.mark.requirement("AGENT-40")
@pytest.mark.parametrize("name", CROSSOVERS)
def test_the_incoming_lows_wait_a_third_down_and_cross_over_without_both_near_full(name: str) -> None:
    """[if] a gated blend runs [then] its lows cross over from a third down and are never both near full, [else stop].

    Before the hit the incoming LO sits at 1/3 knob (KILL for a killed entry); for the crossover the outgoing LO falls to
    1/3 or lower while the incoming rises to flat, and no point has both lows within 3 dB of flat."""
    style = STYLES[name]
    bars = style.default_bars
    low, high = hit_bounds(bars, style.min_body_fade_bars)
    hit = (low + high) / 2
    plan = parse_plan(_plan_doc(name, bars, hit))
    expected = 0.0 if name in KILLED_ENTRY else PRE_HIT_LOW
    assert state_at(plan, hit - 0.5, bar=math.floor(hit - 0.5)).in_low == pytest.approx(expected), name
    cross = crossover_bars(bars - hit)
    assert cross >= CROSSOVER_MIN_BARS
    for step in range(int(hit * 16), int((hit + cross) * 16) + 1):
        row = state_at(plan, step / 16, bar=math.floor(step / 16))
        near_full = _low_db(row.out_low) > -3.0 and _low_db(row.in_low) > -3.0
        assert not near_full, f"{name}: both lows near full at bar {step / 16}"
    # r5: the outgoing LO may sit below the plain crossover where the faders leave no room (the low-band law).
    end = state_at(plan, hit + cross, bar=math.floor(hit + cross))
    assert end.out_low <= PRE_HIT_LOW + 1e-6 and KILL < end.in_low < FLAT, name
    assert state_at(plan, bars, bar=bars).in_low == pytest.approx(FLAT)


@pytest.mark.requirement("AGENT-40")
def test_a_partial_low_crossover_is_no_bassline_clash_but_two_full_lows_are() -> None:
    """[if] both lows are partly present [then] validation counts no clash; two lows near full still count, [else stop]."""
    out, inc = profile("trk-out"), profile("trk-in")  # both windows inside a chorus: strong bass on both tracks
    crossover = _plan_doc("bass_swap_blend", 16, 8.0)
    crossover["out"]["window"]["start_bar"], crossover["in"]["window"]["start_bar"] = 40, 33
    assert validate_plan(parse_plan(crossover), out, inc).metrics["bass_overlap_bars"] == 0
    both_full = {**crossover, "events": list(crossover["events"])}
    both_full["events"] = [*both_full["events"], {"at_bar": 0, "deck": IN_DECK, "set": {"eq_low": FLAT}}]
    both_full["bass_entry"] = None  # the gate is not under test here; only the clash count
    assert validate_plan(parse_plan(both_full), out, inc).metrics["bass_overlap_bars"] > 0, (
        "if two full basslines are not counted then the clash rule overshoots"
    )


@pytest.mark.requirement("AGENT-40")
@pytest.mark.parametrize("name", sorted(SWAPS))
def test_the_bass_swap_stays_a_hard_swap_on_the_hit(name: str) -> None:
    """[if] a swap style runs [then] its incoming lows are killed until the hit and open ON it, [else stop].

    The outgoing lows are gone a bar later (D14: the swap stays a first-class choice beside the crossover)."""
    from apps.autodj.styles import SWAP_EDGE_BARS

    style = STYLES[name]
    bars = style.default_bars
    low, high = hit_bounds(bars, style.min_body_fade_bars)
    hit = (low + high) / 2
    plan = parse_plan(_plan_doc(name, bars, hit))
    assert state_at(plan, hit - 0.25, bar=math.floor(hit - 0.25)).in_low == 0.0
    assert KILL < state_at(plan, hit, bar=math.floor(hit)).in_low < FLAT
    gone = hit + SWAP_EDGE_BARS
    assert state_at(plan, gone, bar=math.floor(gone)).out_low == pytest.approx(0.0)


@pytest.mark.requirement("AUTODJ-15036")
@pytest.mark.parametrize("name", sorted(SWAPS))
def test_swap_body_power_clamp_leaves_incoming_at_unity_on_the_hit(name: str) -> None:
    """[if] a swap style is compiled [then] incoming fader is 1.0 on the hit after BODY_POWER, [else stop]."""
    style = STYLES[name]
    bars = style.default_bars
    low, high = hit_bounds(bars, style.min_body_fade_bars)
    hit = (low + high) / 2
    plan = parse_plan(_plan_doc(name, bars, hit))
    on_hit = state_at(plan, hit, bar=math.floor(hit))
    assert on_hit.in_fader == pytest.approx(1.0), f"{name}: BODY_POWER trimmed the hit below unity"


@pytest.mark.requirement("AUTODJ-15036")
@pytest.mark.parametrize("name", sorted(SWAPS))
def test_swap_outgoing_fader_holds_through_swap_edge_after_the_hit(name: str) -> None:
    """[if] swap edge is unchanged [then] outgoing fader holds through SWAP_EDGE_BARS, [else stop]."""
    from apps.autodj.styles import SWAP_EDGE_BARS

    style = STYLES[name]
    bars = style.default_bars
    low, high = hit_bounds(bars, style.min_body_fade_bars)
    hit = (low + high) / 2
    plan = parse_plan(_plan_doc(name, bars, hit))
    on_hit = state_at(plan, hit, bar=math.floor(hit))
    edge = state_at(plan, hit + SWAP_EDGE_BARS - 1 / 32, bar=math.floor(hit + SWAP_EDGE_BARS - 1 / 32))
    assert edge.out_fader == pytest.approx(on_hit.out_fader, abs=1e-6), f"{name}: outgoing faded across the hit"


@pytest.mark.requirement("AGENT-42")
@pytest.mark.requirement("AUTODJ-15036")
@pytest.mark.parametrize("name", sorted(SWAPS))
def test_a_swap_lands_its_hit_at_full_and_starts_the_fade_after_it(name: str) -> None:
    """[if] a swap style runs [then] its hit lands at full before the outgoing fades, [else stop].

    The incoming is at unity ON the hit and the outgoing fader holds through the swap edge, so the fade never muffles
    the hit (the maintainer, p10)."""
    from apps.autodj.styles import SWAP_EDGE_BARS

    style = STYLES[name]
    bars = style.default_bars
    low, high = hit_bounds(bars, style.min_body_fade_bars)
    hit = (low + high) / 2
    plan = parse_plan(_plan_doc(name, bars, hit))
    on_hit = state_at(plan, hit, bar=math.floor(hit))
    assert on_hit.in_fader == pytest.approx(1.0), f"{name}: the incoming is not at unity on the hit"
    edge = state_at(plan, hit + SWAP_EDGE_BARS - 1 / 32, bar=math.floor(hit + SWAP_EDGE_BARS - 1 / 32))
    assert edge.out_fader == pytest.approx(on_hit.out_fader, abs=1e-6), f"{name}: the outgoing faded across the hit"
    # Control: the outgoing does fade after the edge (the hold is not a stuck fader).
    later = hit + SWAP_EDGE_BARS + 2
    assert state_at(plan, later, bar=math.floor(later)).out_fader < on_hit.out_fader - 0.05


@pytest.mark.requirement("AGENT-44")
@pytest.mark.parametrize("name", LEGACY_GATED)
def test_the_two_bodies_never_sum_above_one_deck_after_the_hit(name: str) -> None:
    """[if] a gated blend runs past its hit [then] the two bodies stay within one deck in power, [else stop].

    Incoming fader squared plus (outgoing fader times its mid EQ) squared; the outgoing mids never drop below -6 dB
    (r7: nothing clips by construction)."""
    from apps.autodj.styles import knob_amp

    style = STYLES[name]
    bars = style.default_bars
    low, high = hit_bounds(bars, style.min_body_fade_bars)
    hit = (low + high) / 2
    plan = parse_plan(_plan_doc(name, bars, hit))
    # AGENT-42 (D16): swap lands at unity on the hit, so the swap edge may run up to 1.12 decks in power.
    power_ceil = 1.12 if name in SWAPS else 1.03
    for s in range(int(hit * 32) + 1, bars * 32 - 1):
        mid = _Replay(list(plan.events)).value(OUT_DECK, "eq_mid", s / 32, FLAT)
        row = state_at(plan, s / 32, bar=math.floor(s / 32))
        power = row.in_fader**2 + (row.out_fader * knob_amp(mid)) ** 2
        assert power <= power_ceil, f"{name}: bodies sum to {power:.3f} of one deck at {s / 32}"
        assert knob_amp(mid) >= 0.5 - 0.02, f"{name}: the outgoing mids drop below -6 dB at {s / 32}"


@pytest.mark.requirement("AGENT-45")
@pytest.mark.parametrize("name", CROSSOVERS)
def test_the_outgoing_lows_hold_a_third_down_through_the_switch(name: str) -> None:
    """[if] a crossover runs [then] the outgoing LO holds through the capped switch, [else stop].

    Never killed on the hit; the incoming low is near-flat but trims for the 0.97 target."""
    if name in KILLED_ENTRY:
        pytest.skip("a killed entry crosses from KILL, not from the park")
    style = STYLES[name]
    bars = style.default_bars
    low, high = hit_bounds(bars, style.min_body_fade_bars)
    hit = (low + high) / 2
    plan = parse_plan(_plan_doc(name, bars, hit))
    cross = crossover_bars(bars - hit)
    for s in range(int(hit * 32), int((hit + cross) * 32) + 1):
        row = state_at(plan, s / 32, bar=math.floor(s / 32))
        assert row.out_low >= PRE_HIT_LOW - 1e-6, f"{name}: outgoing LO {row.out_low:.3f} below 1/3 at {s / 32}"
    assert KILL < state_at(plan, hit + cross, bar=math.floor(hit + cross)).in_low < FLAT
    assert state_at(plan, bars, bar=bars).in_low == pytest.approx(FLAT)
    # Control: after the crossover the outgoing LO does fall away (the hold is not a stuck knob).
    end = bars - 0.25
    assert state_at(plan, end, bar=math.floor(end)).out_low < PRE_HIT_LOW - 0.1


@pytest.mark.requirement("AGENT-46")
@pytest.mark.parametrize("name", CROSSOVERS)
def test_the_crossover_lows_stay_at_one_deck_unless_the_trim_cap_binds(name: str) -> None:
    """[if] a crossover runs [then] its two lows stay at one deck in amplitude, else the trim is at its cap, [else stop].

    Round 20: the maintainer's knob positions stand and the incoming fader gives up at most CROSSOVER_TRIM_DB, never going under
    its pre-hit level, to bound the lows, since beatmatched kicks add coherently."""
    from apps.autodj.styles import CROSSOVER_TRIM_FLOOR, knob_amp

    if name in KILLED_ENTRY:
        pytest.skip("a killed entry crosses from KILL, not from the park")
    style = STYLES[name]
    bars = style.default_bars
    low, high = hit_bounds(bars, style.min_body_fade_bars)
    hit = (low + high) / 2
    plan = parse_plan(_plan_doc(name, bars, hit))
    cross = crossover_bars(bars - hit)
    pre = 10 ** (-6 / 20)
    capped = 0
    for s in range(int(hit * 64), int((hit + cross) * 64) + 1):
        row = state_at(plan, s / 64, bar=math.floor(s / 64))
        lows = row.out_fader * knob_amp(row.out_low) + row.in_fader * knob_amp(row.in_low)
        untrimmed = pre + (1.0 - pre) * min(1.0, (s / 64 - hit) / cross)
        at_cap = row.in_fader <= max(pre, untrimmed * CROSSOVER_TRIM_FLOOR) + 0.02
        capped += at_cap
        if s / 64 >= hit + cross:
            assert lows <= LOW_BAND_TARGET + 1e-6, f"{name}: lows {lows:.3f} after the switch at {s / 64}"
        else:
            # Before the nominal switch the legacy 2 dB fader trim may bind while the knob trajectory is preserved.
            assert lows <= 1.0 + 0.05 or at_cap, f"{name}: lows {lows:.3f} with the trim under its cap at {s / 64}"
    # Control: the trim is not always at its cap (it bounds the lows, it is not a blanket 2 dB cut).
    assert capped < (cross * 64) / 2, f"{name}: the trim sits at its cap for most of the crossover"


# ----- Three-band fade: replay compiled controls, including hoisted parks ------------------------------------------


def _compiled_band_replay(bars: int, hit: float, out_deck: int, in_deck: int) -> _Replay:
    """Translate the actual page order back to lanes, preserving prepare and same-bar ordering."""
    document = _plan_doc("three_band_fade", bars, hit)
    document["out"]["deck"], document["in"]["deck"] = out_deck, in_deck
    document["events"] = STYLES["three_band_fade"].build(bars, out_deck, in_deck, hit)
    order = compile_plan(parse_plan(document), profile("trk-in"), plan_id="three-band-power")["plan"]
    events: list[PlanEvent] = []
    rows = [{"at_bar": 0.0, "command": command} for command in order["prepare"]] + order["events"]
    for row in rows:
        ramp = row.get("ramp")
        command = ramp["command"] if ramp is not None else row["command"]
        kind = command["type"]
        if kind == "play":
            events.append(PlanEvent(row["at_bar"], command["deck"], "do", "play" if command["playing"] else "stop"))
        elif kind in {"eq", "fader"}:
            name = "eq_" + command["band"] if kind == "eq" else "fader"
            events.append(
                PlanEvent(
                    row["at_bar"],
                    command["deck"],
                    "ramp" if ramp is not None else "set",
                    name,
                    ramp["to"] if ramp is not None else command["value"],
                    ramp["over_bars"] if ramp is not None else 0.0,
                )
            )
    return _Replay(events)


def _compiled_gated_replay(
    name: str,
    bars: int,
    hit: float,
    out_deck: int,
    in_deck: int,
    *,
    authored_events: list[dict[str, Any]] | None = None,
) -> _Replay:
    """Replay the compiled fader and low-EQ commands for a real gated style."""
    document = _plan_doc(name, bars, hit)
    document["out"]["deck"], document["in"]["deck"] = out_deck, in_deck
    document["events"] = (
        STYLES[name].build(bars, out_deck, in_deck, hit) if authored_events is None else authored_events
    )
    order = compile_plan(parse_plan(document), profile("trk-in"), plan_id=f"{name}-low-ceiling")["plan"]
    events: list[PlanEvent] = []
    rows = [{"at_bar": 0.0, "command": command} for command in order["prepare"]] + order["events"]
    for row in rows:
        ramp = row.get("ramp")
        command = ramp["command"] if ramp is not None else row["command"]
        kind = command["type"]
        if kind == "play":
            events.append(PlanEvent(row["at_bar"], command["deck"], "do", "play" if command["playing"] else "stop"))
        elif kind in {"eq", "fader"} and (kind == "fader" or command["band"] == "low"):
            name = "eq_low" if kind == "eq" else "fader"
            events.append(
                PlanEvent(
                    row["at_bar"],
                    command["deck"],
                    "ramp" if ramp is not None else "set",
                    name,
                    ramp["to"] if ramp is not None else command["value"],
                    ramp["over_bars"] if ramp is not None else 0.0,
                )
            )
    return _Replay(events)


@pytest.mark.parametrize("name", CAP_BOUNDED_GATED)
@pytest.mark.parametrize("edge", ["earliest", "latest"])
@pytest.mark.parametrize(("out_deck", "in_deck"), [(1, 2), (2, 1)])
@pytest.mark.requirement("AUTODJ-16691")
def test_compiled_gated_low_band_ceiling_covers_switch_and_ramps(
    name: str, edge: str, out_deck: int, in_deck: int
) -> None:
    """[if] a gated plan is compiled [then] each capped ramp segment stays below 0.97, [else stop]."""
    chosen = STYLES[name]
    bars = chosen.default_bars
    low, high = hit_bounds(bars, chosen.min_body_fade_bars)
    hit = low if edge == "earliest" else high
    replay = _compiled_gated_replay(name, bars, hit, out_deck, in_deck)
    start = hit if name == "bass_swap_blend" else hit + crossover_bars(bars - hit)
    samples = {start, bars - 1e-6}
    samples.update(step / 64 for step in range(math.ceil(start * 64), bars * 64))
    maxima = max(_compiled_low_sum(replay, out_deck, in_deck, at) for at in samples)
    assert maxima <= LOW_BAND_TARGET + 1e-6
    boundaries = _compiled_low_ramp_boundaries(replay, out_deck, in_deck, start, bars)
    assert len(boundaries) >= 2
    for left, right in pairwise(boundaries):
        right_probe = right - 1e-9
        f_out = max(replay.value(out_deck, "fader", left, 1.0), replay.value(out_deck, "fader", right_probe, 1.0))
        f_in = max(replay.value(in_deck, "fader", left, 1.0), replay.value(in_deck, "fader", right_probe, 1.0))
        out_low = max(
            knob_amp(replay.value(out_deck, "eq_low", left, FLAT)),
            knob_amp(replay.value(out_deck, "eq_low", right_probe, FLAT)),
        )
        in_low = max(
            knob_amp(replay.value(in_deck, "eq_low", left, FLAT)),
            knob_amp(replay.value(in_deck, "eq_low", right_probe, FLAT)),
        )
        envelope = f_out * out_low + f_in * in_low
        assert envelope <= LOW_BAND_TARGET + 2e-6, (name, edge, left, right, envelope)
        for fraction in (0.25, 0.5, 0.75):
            at = left + (right - left) * fraction
            assert _compiled_low_sum(replay, out_deck, in_deck, at) <= envelope + 2e-6, (
                name,
                edge,
                left,
                right,
                at,
            )
    on_switch = start
    if name == "bass_swap_blend":
        assert replay.value(in_deck, "fader", on_switch, 1.0) == pytest.approx(1.0)
        assert replay.value(out_deck, "eq_low", on_switch, FLAT) == pytest.approx(KILL)
        assert knob_amp(replay.value(in_deck, "eq_low", on_switch, FLAT)) >= 0.9
    assert KILL < replay.value(in_deck, "eq_low", on_switch, FLAT) < FLAT
    assert replay.value(in_deck, "eq_low", bars, FLAT) == pytest.approx(FLAT)


def _compiled_low_sum(replay: _Replay, out_deck: int, in_deck: int, at: float) -> float:
    return replay.value(out_deck, "fader", at, 1.0) * knob_amp(
        replay.value(out_deck, "eq_low", at, FLAT)
    ) + replay.value(in_deck, "fader", at, 1.0) * knob_amp(replay.value(in_deck, "eq_low", at, FLAT))


def _compiled_low_ramp_boundaries(
    replay: _Replay, out_deck: int, in_deck: int, start: float, end: float
) -> list[float]:
    boundaries = {start, end}
    for event in replay._events:
        if event.deck not in (out_deck, in_deck) or event.name not in {"fader", "eq_low"} or event.kind != "ramp":
            continue
        if start <= event.at_bar <= end:
            boundaries.add(event.at_bar)
        finish = event.at_bar + event.over_bars
        if start <= finish <= end:
            boundaries.add(finish)
    return sorted(boundaries)


@pytest.mark.parametrize("fade_shape", ["equal_power", "smooth", "dipped"])
@pytest.mark.requirement("AUTODJ-16691")
def test_compiled_parametric_shapes_bound_a_high_prehit_gain_at_the_no_tail_edge(fade_shape: str) -> None:
    """[if] a gated shape has 0.9 pre-hit gain and no tail [then] its low ceiling still holds, [else stop]."""
    pre_hit_db = 20.0 * math.log10(0.9)
    params = StyleParams(volume="crossfade", fade_shape=fade_shape, min_body_fade_bars=2, pre_hit_db=pre_hit_db)
    bars, hit = 4, 2.0
    assert crossover_bars(bars - hit) == bars - hit
    events = parametric_builder(params)(bars, OUT_DECK, IN_DECK, hit)
    replay = _compiled_gated_replay("crossfade", bars, hit, OUT_DECK, IN_DECK, authored_events=events)
    assert _compiled_low_sum(replay, OUT_DECK, IN_DECK, bars - 1e-6) <= LOW_BAND_TARGET + 1e-6
    assert replay.value(IN_DECK, "eq_low", hit, FLAT) < FLAT
    assert replay.value(IN_DECK, "eq_low", bars, FLAT) == pytest.approx(FLAT)


def _compiled_band_gain(replay: _Replay, deck: int, band: str, at: float, *, outgoing: bool) -> float:
    if not replay.playing(deck, at, outgoing):
        return 0.0
    return replay.value(deck, "fader", at, 1.0) * knob_amp(replay.value(deck, "eq_" + band, at, FLAT))


@pytest.mark.parametrize("bars", [12, 15, 16, 17, 32])
@pytest.mark.parametrize("placement", ["early", "default", "latest", "fractional"])
@pytest.mark.parametrize(("out_deck", "in_deck"), [(1, 2), (2, 1)])
@pytest.mark.requirement("TRANSAI-12185")
def test_three_band_fade_compiled_crossings_keep_one_deck_of_power(
    bars: int, placement: str, out_deck: int, in_deck: int
) -> None:
    """[if] three bands cross after the hit [then] compiled gains retain unity power, [else stop]."""
    hits = {
        "early": 2.0,
        "default": float(min(bars - 8, round(0.75 * bars))),
        "latest": float(bars - 8),
        "fractional": 2.5,
    }
    hit = hits[placement]
    body = bars - hit
    low, mid, high = [math.floor(hit + body * fraction + 0.5) for fraction in (0.25, 0.5, 0.75)]
    windows = {
        "low": (low - 0.5, low + 0.5),
        "mid": (mid - body / 4, mid + body / 4),
        "high": (2 * high - bars, float(bars)),
    }
    replay = _compiled_band_replay(bars, hit, out_deck, in_deck)
    for band, center in zip(("low", "mid", "high"), (low, mid, high), strict=True):
        start, end = windows[band]
        assert hit <= start < center < end <= bars
        samples = sorted(
            {
                start,
                float(center),
                end,
                *[step / 64 for step in range(math.ceil(start * 64), math.floor(end * 64) + 1)],
            }
        )
        differences = []
        for at in samples:
            out_gain = _compiled_band_gain(replay, out_deck, band, at, outgoing=True)
            in_gain = _compiled_band_gain(replay, in_deck, band, at, outgoing=False)
            db = 10 * math.log10(out_gain**2 + in_gain**2)
            assert -1.5 <= db <= 1.5, (bars, hit, band, at, db)
            differences.append((at, out_gain - in_gain))
            if band == "low":
                out_low = replay.value(out_deck, "eq_low", at, FLAT)
                in_low = replay.value(in_deck, "eq_low", at, FLAT)
                assert out_low >= PRE_HIT_LOW - 1e-6
                assert not (_low_db(out_low) > -3.0 and _low_db(in_low) > -3.0)
        crossings = [
            left[0] + (right[0] - left[0]) * left[1] / (left[1] - right[1])
            for left, right in pairwise(differences)
            if left[1] > 0 >= right[1]
        ]
        assert len(crossings) == 1, (bars, hit, band, crossings)
        assert crossings[0] == pytest.approx(center, abs=1 / 64), (bars, hit, band, crossings)
        assert replay.value(in_deck, "eq_" + band, end, FLAT) == pytest.approx(FLAT)
    # The low handover is one bar; its raw outgoing knob stays killed after its extra-bar deadline.
    deadline = low + 1.5
    assert replay.value(out_deck, "eq_low", low + 0.5, FLAT) == pytest.approx(PRE_HIT_LOW, abs=1e-6)
    assert replay.value(in_deck, "fader", low, 1.0) == pytest.approx(1.0)
    for step in range(math.ceil(deadline * 64), bars * 64):
        at = step / 64
        assert replay.value(out_deck, "eq_low", at, FLAT) == pytest.approx(KILL)
        assert _compiled_band_gain(replay, out_deck, "low", at, outgoing=True) <= 0.1
    for step in range(math.floor(hit * 64)):
        at = step / 64
        assert replay.value(out_deck, "fader", at, 1.0) == 1.0
        for band in ("low", "mid", "high"):
            assert replay.value(out_deck, "eq_" + band, at, FLAT) == FLAT
    assert replay.value(in_deck, "eq_low", hit, FLAT) == pytest.approx(PRE_HIT_LOW)
    assert replay.value(in_deck, "eq_mid", 0.0, FLAT) == KILL
    assert replay.value(in_deck, "eq_high", 0.0, FLAT) == KILL
    assert not replay.playing(out_deck, bars, True)
    assert replay.value(out_deck, "fader", bars, 1.0) == 1.0
    for band in ("low", "mid", "high"):
        assert replay.value(out_deck, "eq_" + band, bars, FLAT) == FLAT


# ----- #10154: the dissolve (Spotify Dissolve and Surge) ------------------------------------------------------------


@pytest.mark.requirement("TRANSAI-16875")
def test_dissolve_lands_the_bass_swap_on_the_handover_without_a_lull() -> None:
    """[if] no lull exists [then] dissolve swaps at the end but lull_then_drop is refused, [else stop]."""
    incoming = profile("trk-in", arrangement=LATE_DROP)
    placed = place_hit(STYLES["dissolve"], _out_window("outro", 0.9), incoming, 17, 16)
    assert placed.refused is None, placed.refused
    assert placed.hit_bar == 16.0
    refused = place_hit(STYLES["lull_then_drop"], _out_window("outro", 0.9), incoming, 17, 16)
    assert refused.refused is not None and "not a lull" in refused.refused


@pytest.mark.requirement("TRANSAI-16875")
def test_dissolve_half_highpass_is_the_only_outgoing_move_before_its_hit() -> None:
    """[if] dissolve runs [then] only its half highpass may move before the hit, [else stop]."""
    out, inc = profile("trk-out"), profile("trk-in", arrangement=LATE_DROP)
    document = _plan_doc("dissolve", 16, 16.0)
    assert not [e for e in validate_plan(parse_plan(document), out, inc).errors if "D11" in e]
    for extra in (
        {"at_bar": 8.0, "deck": OUT_DECK, "set": {"filter": HIGHPASS_SWEEP}},
        {"at_bar": 8.0, "deck": OUT_DECK, "set": {"fader": 0.5}},
    ):
        refused = validate_plan(parse_plan(document | {"events": [*document["events"], extra]}), out, inc)
        assert any("before the incoming bass lands at bar 16 (D11)" in e for e in refused.errors), extra
