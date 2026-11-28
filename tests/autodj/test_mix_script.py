"""MIXSCRIPT-16451: the mix script parser and its pure scheduler (Performer)."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.autodj.mix_script import MixScriptError, Performer, parse_mix_script, start_values_from_mirror

EXAMPLE = Path(__file__).resolve().parents[2] / "apps" / "autodj" / "mix_scripts" / "low_swap_loop.mix"
HEAD = "script t\nclock D1\n"


def _parse(body: str):
    return parse_mix_script(HEAD + body)


@pytest.mark.requirement("MIXSCRIPT-16451")
def test_the_shipped_example_parses_and_loops_forever() -> None:
    """[if] the repo's example script parses as a 24-bar endless loop on deck 1's clock [then] it ships, [else stop]."""
    script = parse_mix_script(EXAMPLE.read_text())
    assert (script.name, script.clock, script.loop_beats, script.length_beats) == ("low_swap_loop", 1, 96.0, None)
    assert "<TRACK_A>" in EXAMPLE.read_text()


@pytest.mark.requirement("MIXSCRIPT-16451")
@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("@0 D1 wobble 1\n", "unknown control 'wobble'"),
        ("@0 D1 eq_low 1.5\n", "outside 0..1"),
        ("@0 D1 color_fx flanger\n", "color_fx takes"),
        ("@0..4 D1 eq_low 0\n", "use '-> <value>'"),
        ("@0 D1 eq_low -> 0\n", "a ramp needs a range"),
        ("@0 repeat 2 every 4\n@2..6 D1 fader -> 0\nend\n", "runs past the end of its 4-bar pass"),
        ("@0 repeat 2 every 4\n@0 D1 fader 0\n", "repeat has no 'end'"),
        ("end\n", "'end' without an open repeat"),
        ("@0 repeat forever every 4\n@0 D1 fader 0\nend\n@8 D1 fader 1\n", "nothing may follow"),
        ("@0 repeat 2 every 8\n@0 repeat forever every 4\nend\nend\n", "only at the top level"),
        ("@4 D1 fader 0\n@0 repeat forever every 4\nend\n", "must finish before"),
        ("@0 D5 fader 0\n", "expected D1..D4 or mix"),
    ],
)
def test_a_bad_line_is_refused_with_its_line_named(body: str, message: str) -> None:
    """[if] an unknown control, out-of-range value or malformed block is refused naming it [then] fail fast holds, [else stop]."""
    with pytest.raises(MixScriptError, match=message):
        _parse(body)


@pytest.mark.requirement("MIXSCRIPT-16451")
def test_a_finite_repeat_expands_pass_by_pass() -> None:
    """[if] repeat 3 every 2 puts its move at bars 1, 3 and 5 [then] finite repeats expand right, [else stop]."""
    script = _parse("@1 repeat 3 every 2\n@0 D1 eq_low kill\nend\n")
    assert [move.at for move in script.moves] == [4.0, 12.0, 20.0]
    assert script.length_beats == 20.0


@pytest.mark.requirement("MIXSCRIPT-16451")
def test_a_ramp_moves_from_the_live_value_to_its_target() -> None:
    """[if] a 1-bar fader ramp from the mirror's 1.0 to 0 sends 0.5 halfway and 0 at the end [then] ramps work, [else stop]."""
    performer = Performer(_parse("@0..1 D2 fader -> 0\n"), {(2, "fader"): 1.0})
    assert performer.tick(0.0) == []  # already at 1.0, nothing to send
    assert performer.tick(2.0) == [{"type": "fader", "deck": 2, "value": 0.5}]
    assert performer.tick(4.0) == [{"type": "fader", "deck": 2, "value": 0.0}]
    assert performer.finished(4.0)


@pytest.mark.requirement("MIXSCRIPT-16451")
def test_a_forever_loop_fires_each_pass_and_sends_only_changes() -> None:
    """[if] each pass of a forever loop re-fires its kill and its ramp but repeats no unchanged value [then] looping works, [else stop]."""
    performer = Performer(_parse("@0 repeat forever every 1\n@0 D1 eq_low kill\n@0.5..1 D1 eq_low -> full\nend\n"))
    assert performer.tick(0.0) == [{"type": "eq", "deck": 1, "value": 0.0, "band": "low"}]
    assert performer.tick(1.0) == []  # the ramp has not begun
    assert performer.tick(3.0) == [{"type": "eq", "deck": 1, "value": 0.5, "band": "low"}]
    assert performer.tick(4.0) == [{"type": "eq", "deck": 1, "value": 0.0, "band": "low"}]  # pass 2's kill wins
    assert performer.pass_index(4.0) == 1
    assert performer.tick(5.0) == []
    assert performer.tick(7.0)[0]["value"] == 0.5
    assert not performer.finished(1e6)


@pytest.mark.requirement("MIXSCRIPT-16451")
def test_color_fx_picks_the_effect_then_the_knob_ramps_from_dry() -> None:
    """[if] color_fx echo then a knob ramp to 0.8 sends the effect, then 0.65 halfway, then dry on off [then] color FX is scriptable, [else stop]."""
    performer = Performer(_parse("@0 D1 color_fx echo\n@0..1 D1 color -> 0.8\n@1 D1 color_fx off\n"))
    first = performer.tick(0.0)
    assert {"type": "color_fx", "deck": 1, "effect": "echo"} in first
    assert performer.tick(2.0) == [{"type": "filter", "deck": 1, "value": 0.65}]
    assert performer.tick(4.0) == [{"type": "color_fx", "deck": 1, "effect": "filter", "value": 0.5}]


@pytest.mark.requirement("MIXSCRIPT-16451")
def test_filter_and_color_are_one_knob_and_an_effect_switch_returns_it_to_dry() -> None:
    """[if] a filter ramp after color_fx space leaves from dry, since filter and color share the knob [then] sweeps start clean, [else stop]."""
    performer = Performer(_parse("@0 D1 color 0.9\n@1 D1 color_fx space\n@1..2 D1 filter -> 0.1\n"))
    assert performer.tick(0.0) == [{"type": "filter", "deck": 1, "value": 0.9}]
    assert performer.tick(4.0) == [{"type": "color_fx", "deck": 1, "effect": "space"}]
    assert performer.tick(6.0) == [{"type": "filter", "deck": 1, "value": 0.3}]


@pytest.mark.requirement("MIXSCRIPT-16451")
def test_crossfader_and_transport_commands_match_the_cli_verbs() -> None:
    """[if] mix, play and stop moves build the same bus commands the opendj verbs do [then] the page accepts them, [else stop]."""
    performer = Performer(_parse("@0 mix 0.25\n@0 D2 play\n@1 D2 stop\n"))
    assert performer.tick(0.0) == [{"type": "crossfader", "value": 0.25}, {"type": "play", "playing": True, "deck": 2}]
    assert performer.tick(4.0) == [{"type": "play", "playing": False, "deck": 2}]


@pytest.mark.requirement("MIXSCRIPT-16451")
def test_start_values_read_the_mirror_mixer() -> None:
    """[if] the mirror's channel knobs and crossfader become the ramps' start values [then] runs start smooth, [else stop]."""
    mirror = {"mixer": {"crossfader": 0.5, "channels": {"1": {"fader": 1, "eq_low": 0.5, "assign": "A"}}}}
    assert start_values_from_mirror(mirror) == {(None, "crossfader"): 0.5, (1, "fader"): 1.0, (1, "eq_low"): 0.5}
