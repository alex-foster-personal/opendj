"""``stem_swap`` / ``vocal_handoff`` ducks the outgoing vocals before the incoming's first vocal bar (#15599).

Single-line intent:
  - [if] 6 s of vocal overlap does not duck the outgoing vocals to 0 one beat before the incoming sings [then] fail, [else stop].
  - [if] 1.5 s of vocal overlap still emits any stem_vocals event [then] fail, [else stop].
  - [if] stem_swap is not available, or a not-built stem variant is listed available [then] fail, [else stop].
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from apps.autodj.styles import list_styles, style
from apps.autodj.vocal_handoff import DUCK_BEATS, VOCAL_OVERLAP_MAX_S, vocal_cue
from tests.autodj.fixtures import profile

pytestmark = pytest.mark.requirement("AUTODJ-15957")

#: 160 BPM: one bar is 1.5 s, so the vocal overlap is a whole number of bars.
BPM = 160.0
OUT_DECK, IN_DECK = 1, 2


def _pair(out_vocal_bars: range, in_vocal_bars: range) -> tuple[Any, Any]:
    out, inn = profile("trk-vh-out", bpm=BPM), profile("trk-vh-in", bpm=BPM)
    out_map = tuple(0.8 if bar in out_vocal_bars else 0.0 for bar in range(1, out.bars + 1))
    in_map = tuple(0.8 if bar in in_vocal_bars else 0.0 for bar in range(1, inn.bars + 1))
    return replace(out, bar_vocals=out_map), replace(inn, bar_vocals=in_map)


def _value_at(events: list[dict[str, Any]], deck: int, control: str, bar: float) -> float | None:
    """The control's value at ``bar``: sets jump, ramps move linearly from the value before them."""
    value: float | None = None
    for event in sorted(events, key=lambda e: e["at_bar"]):
        if event.get("deck") != deck or event["at_bar"] > bar:
            continue
        if control in event.get("set", {}):
            value = event["set"][control]
        elif control in event.get("ramp", {}):
            target, start, over = event["ramp"][control], event["at_bar"], event["over_bars"]
            u = min(1.0, (bar - start) / over)
            value = target if value is None else value + (target - value) * u
    return value


def _stem_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in events if "stem_vocals" in {**e.get("set", {}), **e.get("ramp", {})}]


def test_six_seconds_of_overlap_ducks_the_outgoing_vocals_before_the_incoming_sings() -> None:
    # Outgoing sings on plan bars 0..11, incoming from plan bar 8: four shared bars, 6.0 s at 160 BPM.
    out, inn = _pair(range(1, 13), range(9, 17))
    cue = vocal_cue(out, inn, 1, 1, 16)
    assert cue.overlap_s == pytest.approx(6.0)
    assert cue.in_first_vocal_bar == 8.0

    events = style("stem_swap").build(16, OUT_DECK, IN_DECK, vocals=cue)

    one_beat_before = cue.in_first_vocal_bar - 0.25
    assert _value_at(events, OUT_DECK, "stem_vocals", one_beat_before) == pytest.approx(0.0, abs=1e-6)
    assert _value_at(events, OUT_DECK, "stem_vocals", one_beat_before - DUCK_BEATS * 0.25) == pytest.approx(1.0)
    assert all(e["deck"] == OUT_DECK for e in _stem_events(events))
    # The outgoing deck is left with its vocals up for the next track loaded there.
    assert _value_at(events, OUT_DECK, "stem_vocals", 16.0) == 1.0


def test_overlap_at_one_and_a_half_seconds_keeps_the_crossfade_and_no_stem_events() -> None:
    # Outgoing sings on plan bars 0..11, incoming from plan bar 11: one shared bar, 1.5 s.
    out, inn = _pair(range(1, 13), range(12, 17))
    cue = vocal_cue(out, inn, 1, 1, 16)
    assert cue.overlap_s == pytest.approx(1.5) and cue.overlap_s <= VOCAL_OVERLAP_MAX_S

    events = style("stem_swap").build(16, OUT_DECK, IN_DECK, vocals=cue)

    assert _stem_events(events) == []
    faders = {e["deck"] for e in events if "fader" in {**e.get("set", {}), **e.get("ramp", {})}}
    assert faders == {OUT_DECK, IN_DECK}
    assert _value_at(events, IN_DECK, "fader", 16.0) == pytest.approx(1.0)


def test_catalog_lists_stem_swap_available_and_the_other_stem_variants_refused() -> None:
    rows = {row["name"]: row for row in list_styles()}

    assert rows["stem_swap"]["available"] is True
    assert rows["stem_swap"]["params"]["stems"] == "vocal_handoff"
    for name in ("drum_hold", "bass_stem", "acapella_over"):
        assert rows[name]["available"] is False, name
        assert rows[name]["unavailable_reason"], name
