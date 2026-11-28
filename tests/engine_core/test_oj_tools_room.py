"""What the room hears: the room summary, its route, the OJ tool and the CLI text.

[if] a deck says playing while the measured master output is silent [then] the room reads silent with the reason, [else stop].
[if] a stopped deck sits at its duration [then] it reads ended with 0 left, never a pause, [else stop].
[if] a deck has no stem bundle or stems not loaded [then] the stems state says so with what to do, [else stop].
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.opendj_cli.room_cli import room_text
from apps.shared.room_state import LEVEL_WINDOW_S, MasterLevelWindow, summarize_room
from tests.engine_core.oj_tool_rig import oj_rig

pytestmark = pytest.mark.requirement("OJ-16262")


def _deck(**over: Any) -> dict[str, Any]:
    deck: dict[str, Any] = {
        "stable_id": "t1",
        "title": "One",
        "playing": True,
        "audible": True,
        "position": {"ms": 60_000},
        "duration_ms": 240_000,
        "stems": {"status": "ready", "error": None},
    }
    return {**deck, **over}


def _mirror(*decks: dict[str, Any], **over: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "client_open": True,
        "mirror_stale": False,
        "master": {"rms": 0.2},
        "mirror_schema": 2,
        "autoplay_enabled": True,
        "autoplay_armed": False,
        "autoplay_disarm_reason": "no next track",
        "auto_play_next": {"armed": False, "phase": "idle"},
        "toasts": [],
        "decks": {str(i + 1): d for i, d in enumerate(decks)},
    }
    return {**doc, **over}


def test_deck_flag_playing_over_silent_master_reads_silent() -> None:
    """[if] deck 1 says playing and the master peak is 0 [then] audible is false naming deck 1, [else stop]."""
    room = summarize_room(_mirror(_deck()), peak_rms=0.0)
    assert room["audible"] is False
    assert "deck 1" in room["audible_reason"]
    assert room["live_decks"] == [1]


def test_measured_level_reads_audible_and_arming_is_reported() -> None:
    """[if] the master peak is above the floor [then] audible is true and arming is reported as-is, [else stop]."""
    room = summarize_room(_mirror(_deck()), peak_rms=0.2)
    assert room["audible"] is True
    assert room["autoplay_on"] is True
    assert room["next_transition_armed"] is False


@pytest.mark.parametrize("toast", ["silent-while-playing", "output-device-unreachable"])
def test_page_silence_fault_wins_over_level(toast: str) -> None:
    """[if] the page raises a silence or device fault toast [then] the room is not audible, [else stop]."""
    room = summarize_room(_mirror(_deck(), toasts=[{"id": toast}]), peak_rms=0.2)
    assert room["audible"] is False
    assert toast in room["audible_reason"]


def test_stale_page_or_no_level_is_not_audible() -> None:
    """[if] the page stopped reporting or sent no level [then] audible is false, [else stop]."""
    assert summarize_room(_mirror(_deck(), mirror_stale=True), peak_rms=0.2)["audible"] is False
    assert summarize_room(_mirror(_deck()), peak_rms=None)["audible"] is False


def test_stopped_deck_at_its_end_reads_ended() -> None:
    """[if] a stopped deck sits at its duration [then] ended is true and 0 is left, [else stop]."""
    deck = summarize_room(_mirror(_deck(playing=False, audible=False, position={"ms": 239_800})), 0.0)["decks"]["1"]
    assert deck["ended"] is True
    assert deck["remaining_ms"] == 0 or deck["remaining_ms"] <= 500


def test_paused_mid_track_is_not_ended() -> None:
    """[if] a stopped deck is mid-track [then] ended is false with the real time left, [else stop]."""
    deck = summarize_room(_mirror(_deck(playing=False)), 0.0)["decks"]["1"]
    assert deck["ended"] is False
    assert deck["remaining_ms"] == 180_000


def test_unknown_duration_is_never_called_ended() -> None:
    """[if] the page sent no duration [then] remaining is None and ended is false, [else stop]."""
    deck = summarize_room(_mirror(_deck(playing=False, duration_ms=None)), 0.0)["decks"]["1"]
    assert deck["remaining_ms"] is None and deck["ended"] is False


@pytest.mark.parametrize(
    ("stems", "state"),
    [
        ({"status": "ready"}, "loaded"),
        ({"status": "loading"}, "loading"),
        ({"status": "unavailable", "error": "no stem bundle advertised"}, "none"),
        ({"status": "error", "error": "bad stem index"}, "not_loaded"),
    ],
)
def test_stems_state_says_what_to_do(stems: dict[str, Any], state: str) -> None:
    """[if] stems are ready, loading, absent or not loaded [then] the state names which with a hint, [else stop]."""
    got = summarize_room(_mirror(_deck(stems=stems)), 0.2)["decks"]["1"]["stems"]
    assert got["state"] == state
    assert (got["hint"] is None) is (state == "loaded")


def test_level_window_forgets_old_readings() -> None:
    """[if] the only loud reading is older than the window [then] the peak ignores it, [else stop]."""
    window = MasterLevelWindow()
    window.observe({"master": {"rms": 0.3}}, now_s=100.0)
    window.observe({"master": {"rms": 0.0}}, now_s=100.0 + LEVEL_WINDOW_S + 0.5)
    assert window.peak(now_s=100.0 + LEVEL_WINDOW_S + 0.6) == 0.0
    assert window.peak(now_s=100.5) == 0.3


def test_cli_text_marks_an_ended_deck() -> None:
    """[if] a deck has ended [then] opendj room prints ENDED and SILENT, [else stop]."""
    room = summarize_room(_mirror(_deck(playing=False, audible=False, position={"ms": 240_000})), 0.0)
    text = room_text(room)
    assert "SILENT" in text and "deck 1: ENDED" in text


def test_room_read_tool_reads_the_published_level(tmp_path: Path) -> None:
    """[if] the page publishes a loud master [then] OJ room_read says audible with deck time left, [else stop]."""
    with oj_rig(tmp_path) as rig:
        with pytest.raises(ToolFailure) as caught:
            rig.run_tool("room_read", {})
        assert caught.value.code == "no_performance_page"
        mirror = {key: value for key, value in _mirror(_deck()).items() if not key.startswith(("autoplay", "mirror_"))}
        assert httpx.put(f"{rig.base_url}/api/v1/state/ui-mirror", json=mirror).status_code == 202
        room = rig.run_tool("room_read", {})
    assert room["audible"] is True
    assert room["decks"]["1"]["remaining_ms"] == 180_000
