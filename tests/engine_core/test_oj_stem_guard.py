"""Stems before a stem action: a vocal swap half failed on a track with no stems.

[if] OJ changes a stem on a deck whose stems are not loaded or absent [then] it is refused saying what to do, [else stop].
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from apps.engine_core.assistant import readback
from apps.engine_core.assistant.agent_contract import ToolFailure
from tests.engine_core.test_oj_readback import _PLAYING, _room

pytestmark = pytest.mark.requirement("OJ-16280")


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(readback, "READBACK_SETTLE_S", 0.3)


def _deck(stems: dict[str, Any]) -> dict[str, Any]:
    return {**_PLAYING, "stems": stems}


@pytest.mark.parametrize(
    ("stems", "words"),
    [
        ({"status": "error", "error": "bad stem index"}, "stem_load 1"),
        ({"status": "unavailable", "error": "no stem bundle advertised"}, "has no stems"),
        ({"status": "loading", "error": None}, "still loading"),
    ],
)
def test_stem_mute_without_loaded_stems_says_what_to_do(tmp_path: Path, stems: dict[str, Any], words: str) -> None:
    """[if] stem_mute targets a deck whose stems are not ready [then] the refusal names the next step, [else stop]."""
    with _room(tmp_path, {"1": _deck(stems)}, rms=0.2) as (rig, page):
        with pytest.raises(ToolFailure) as caught:
            rig.run_tool("stem_mute", {"deck": 1, "stem": "vocal", "enabled": True})
        assert words in caught.value.message
        assert page.orders == []


def test_command_stem_verb_is_guarded_too(tmp_path: Path) -> None:
    """[if] OJ sends stem_mute through command on a stemless deck [then] it is refused before sending, [else stop]."""
    with _room(tmp_path, {"1": _deck({"status": "error"})}, rms=0.2) as (rig, page):
        with pytest.raises(ToolFailure):
            rig.run_tool("command", {"verb": "stem_mute deck=1 stem=vocal muted=true"})
        assert page.orders == []


def test_loaded_stems_go_through(tmp_path: Path) -> None:
    """[if] the deck's stems are loaded [then] stem_mute reaches the page, [else stop]."""
    with _room(tmp_path, {"1": _deck({"status": "ready"})}, rms=0.2) as (rig, page):
        rig.run_tool("stem_mute", {"deck": 1, "stem": "vocal", "enabled": True})
    assert len(page.orders) == 1


def test_empty_deck_says_load_a_track(tmp_path: Path) -> None:
    """[if] the deck holds no track [then] the refusal says load a track first, [else stop]."""
    decks = {"1": _PLAYING, "2": {"stable_id": None, "stems": {"status": "unavailable", "error": "no track"}}}
    with _room(tmp_path, decks, rms=0.2) as (rig, _page), pytest.raises(ToolFailure) as caught:
        rig.run_tool("stem_solo", {"deck": 2, "stem": "drums", "enabled": True})
    assert "no track loaded" in caught.value.message
