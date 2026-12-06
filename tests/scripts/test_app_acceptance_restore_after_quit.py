"""restore_after_quit judges the relaunch start menu and the deck Gig brings back.

The 1.0.0-alpha.3 build-3 walk heard a deck that was playing at quit start
again as soon as the app reopened, behind the start menu, and saw every saved
deck loaded there. These tests drive the pure judges with mirror documents.

[if] a deck is loaded, playing or heard behind the relaunch start menu [then] restore_after_quit FAILs, [else stop].
[if] the deck Gig brings back after a normal quit is playing, moving, another track or far from where it was [then] it FAILs, [else stop].
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from scripts import app_acceptance as acc

pytestmark = pytest.mark.requirement("RESCUE-17257")


def _mirror(decks: dict[str, dict[str, Any]] | None = None, shown: bool = True) -> dict[str, Any]:
    empty = {"stable_id": None, "playing": False, "audible": False}
    all_decks = {d: dict(empty) for d in ("1", "2", "3", "4")}
    all_decks.update(decks or {})
    return {"start_menu": {"shown": shown}, "decks": all_decks}


def test_a_clean_start_menu_has_no_problem() -> None:
    assert acc.start_menu_problems([_mirror(), _mirror()], meter_rms_max=0.0) == []
    assert acc.start_menu_problems([_mirror()], meter_rms_max=None) == []


def test_a_deck_loaded_behind_the_menu_fails() -> None:
    problems = acc.start_menu_problems([_mirror(), _mirror({"2": {"stable_id": "sid-b"}})], meter_rms_max=None)
    assert problems == ["deck(s) 2 loaded behind the start menu"]


def test_a_deck_playing_behind_the_menu_fails() -> None:
    problems = acc.start_menu_problems([_mirror({"2": {"stable_id": "sid-b", "playing": True}})], meter_rms_max=None)
    assert "deck(s) 2 playing behind the start menu" in problems


def test_a_fresh_audible_meter_behind_the_menu_fails() -> None:
    problems = acc.start_menu_problems([_mirror()], meter_rms_max=0.05)
    assert problems and "rms 0.0500" in problems[0]


def test_no_samples_or_a_menu_that_went_away_is_a_problem() -> None:
    assert acc.start_menu_problems([], meter_rms_max=None)
    assert acc.start_menu_problems([_mirror(shown=False)], meter_rms_max=None) == [
        "the start menu was not showing for the whole watch"
    ]


def test_the_restored_deck_must_be_the_same_track_paused_near_its_quit_position() -> None:
    deck = {"stable_id": "sid-a", "playing": False}
    assert acc.restored_deck_problem(deck, "sid-a", [60_000.0, 60_000.0], 62_000.0) is None
    assert "PLAYING" in (acc.restored_deck_problem({**deck, "playing": True}, "sid-a", [60_000.0], 62_000.0) or "")
    assert "moved" in (acc.restored_deck_problem(deck, "sid-a", [60_000.0, 61_000.0], 62_000.0) or "")
    assert "not the track" in (acc.restored_deck_problem({**deck, "stable_id": "sid-x"}, "sid-a", [0.0], 0.0) or "")
    assert "from where it was" in (acc.restored_deck_problem(deck, "sid-a", [0.0, 0.0], 62_000.0) or "")


# ----- ax_named_controls (the build-3 walk could read and press nothing by name) -----


def _probe(found: dict[str, str], missing: list[str], trusted: bool = True) -> dict[str, Any]:
    return {"trusted": trusted, "found": found, "missing": missing}


def _press(name: str, took_effect: bool = True, trusted: bool = True) -> dict[str, Any]:
    return {"trusted": trusted, "name": name, "pressed": {"role": "AXButton", "error": 0}, "took_effect": took_effect}


def test_ax_untrusted_is_unknown_with_the_reason_not_a_silent_fallback() -> None:
    verdict, summary = acc.ax_named_controls_verdict([_probe({}, [], trusted=False)], [])
    assert verdict == acc.UNKNOWN
    assert "AXIsProcessTrusted is false" in summary


def test_ax_missing_names_fail_naming_them() -> None:
    probes = [_probe({"Practice": "AXButton"}, ["Gig"]), _probe({}, ["SEPARATE deck 1"])]
    verdict, summary = acc.ax_named_controls_verdict(probes, [_press("Gig")])
    assert verdict == acc.FAIL
    assert "Gig" in summary and "SEPARATE deck 1" in summary


def test_ax_all_found_and_every_press_took_effect_passes() -> None:
    probes = [
        _probe({n: "AXButton" for n in acc.START_MENU_CARD_NAMES}, []),
        _probe({n: "AXButton" for n in acc.GIG_DECK_CONTROL_NAMES}, []),
    ]
    presses = [_press("Gig"), _press("play deck 1"), _press("play deck 1")]
    assert acc.ax_named_controls_verdict(probes, presses)[0] == acc.PASS
    assert acc.ax_named_controls_verdict(probes, [{**_press("Gig"), "pressed": None}])[0] == acc.FAIL


def test_a_press_that_does_nothing_fails() -> None:
    """[if] AXPress answers 0 but the menu stays up or the deck stays stopped, and that reads as PASS [then] the build-4 defect hides, [else stop]."""
    probes = [_probe({n: "AXButton" for n in acc.START_MENU_CARD_NAMES}, [])]
    verdict, summary = acc.ax_named_controls_verdict(probes, [_press("Gig"), _press("play deck 1", took_effect=False)])
    assert verdict == acc.FAIL
    assert "nothing happened" in summary


def test_the_ax_launch_asks_chromium_for_its_full_tree() -> None:
    """[if] the AX launch does not pass the full-tree switch to the app [then] every press is a no-op, [else stop]."""
    assert acc.AX_LAUNCH_ARGS == ("--force-renderer-accessibility",)
    shell = object.__new__(acc.ElectronShell)  # no bundle on disk: launch_argv only reads .app
    shell.app = Path("/Applications/Open DJ.app")
    argv = shell.launch_argv({"HOME": "/h"}, acc.AX_LAUNCH_ARGS)
    assert argv[-2:] == ["--args", "--force-renderer-accessibility"]
    assert "--args" not in shell.launch_argv({"HOME": "/h"})


def test_the_ax_probe_script_ships_beside_the_harness() -> None:
    assert acc.AX_SCRIPT.is_file()
    body = acc.AX_SCRIPT.read_text(encoding="utf-8")
    assert "AXIsProcessTrusted" in body and "AXUIElementPerformAction" in body


def test_separate_is_asked_for_only_on_a_track_with_no_stems() -> None:
    """[if] SEPARATE is required on a deck whose track has stems (it is not shown there) [then] a false FAIL, [else stop]."""
    assert acc.SEPARATE_NAME in acc.gig_deck_control_names({"stems": {"status": "unavailable"}})
    assert acc.SEPARATE_NAME not in acc.gig_deck_control_names({"stems": {"status": "ready"}})
    assert acc.gig_deck_control_names({}) == acc.GIG_DECK_CONTROL_NAMES


def test_the_ax_probe_wakes_the_web_tree_and_presses_only_a_pressable_control() -> None:
    """[if] the probe reads once before Chromium built its tree, or presses label text [then] the build-4 false FAIL, [else stop]."""
    body = acc.AX_SCRIPT.read_text(encoding="utf-8")
    assert "WAKE_ATTEMPTS" in body and "AXWebArea" in body
    assert "AXUIElementCopyActionNames" in body and "names.includes('AXPress')" in body
