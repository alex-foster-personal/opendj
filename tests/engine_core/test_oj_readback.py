"""OJ checks before it says done: the five false "all fine" turns from the megamac wargame.

[if] OJ plays, switches Auto DJ or plays by command [then] the tool result itself carries the room read-back, [else stop].
[if] OJ plays a deck whose track has ended [then] it is refused with the reason and nothing reaches the page, [else stop].
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.engine_core.assistant import readback
from apps.engine_core.assistant.agent import system_prompt
from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.api import ALL_TOOLS
from tests.engine_core.oj_tool_rig import OjRig, oj_rig

pytestmark = pytest.mark.requirement("OJ-16269")

_PLAYING = {
    "stable_id": "t1",
    "title": "One",
    "playing": True,
    "audible": True,
    "position": {"ms": 60_000},
    "duration_ms": 240_000,
}
_ENDED = {
    "stable_id": "t2",
    "title": "Two",
    "playing": False,
    "audible": False,
    "position": {"ms": 239_900},
    "duration_ms": 240_000,
}


@dataclass
class _Page:
    base: str
    decks: dict[str, Any]
    rms: float
    armed: bool = False
    orders: list[dict[str, Any]] = field(default_factory=list)
    _stop: threading.Event = field(default_factory=threading.Event)

    def publish(self) -> None:
        doc = {
            "client_open": True,
            "master": {"rms": self.rms},
            "auto_play_next": {"armed": self.armed, "phase": "idle"},
            "decks": self.decks,
        }
        assert httpx.put(f"{self.base}/api/v1/state/ui-mirror", json=doc).status_code == 202

    def _loop(self) -> None:
        with httpx.Client(base_url=self.base, timeout=10.0) as client:
            while not self._stop.is_set():
                self.publish()
                claimed = client.get("/api/v1/commands/next", params={"wait_ms": 200}).json()
                if claimed is None:
                    continue
                self.orders.append(claimed)
                client.post(
                    f"/api/v1/commands/{claimed['id']}/result",
                    json={"steps": [{"status": "succeeded"}], "mirror_delta": {"changed": {}}},
                ).raise_for_status()

    @contextmanager
    def open(self) -> Iterator[_Page]:
        self.publish()
        thread = threading.Thread(target=self._loop, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self._stop.set()
            thread.join(timeout=5.0)


@pytest.fixture
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(readback, "READBACK_SETTLE_S", 0.3)


@contextmanager
def _room(tmp_path: Path, decks: dict[str, Any], rms: float, armed: bool = False) -> Iterator[tuple[OjRig, _Page]]:
    with oj_rig(tmp_path) as rig, _Page(rig.base_url, decks, rms, armed).open() as page:
        yield rig, page


@pytest.mark.usefixtures("fast")
def test_t11_replaying_an_ended_deck_is_refused(tmp_path: Path) -> None:
    """[if] OJ presses play on a deck whose track ended [then] it is refused naming the next step, [else stop]."""
    with _room(tmp_path, {"1": _PLAYING, "2": _ENDED}, rms=0.2) as (rig, page):
        with pytest.raises(ToolFailure) as caught:
            rig.run_tool("deck_play", {"deck": 2})
        assert "finished" in caught.value.message and "next track" in caught.value.message
        assert "deck 1 is live" in caught.value.message
        assert page.orders == []


@pytest.mark.usefixtures("fast")
def test_t12_command_play_on_an_ended_deck_is_refused(tmp_path: Path) -> None:
    """[if] OJ sends play for an ended deck through command [then] it is refused and nothing is sent, [else stop]."""
    with _room(tmp_path, {"1": _ENDED}, rms=0.0) as (rig, page):
        with pytest.raises(ToolFailure):
            rig.run_tool("command", {"verb": "play 1"})
        assert page.orders == []


@pytest.mark.usefixtures("fast")
def test_t11_play_over_a_silent_master_reads_back_silent(tmp_path: Path) -> None:
    """[if] play succeeds but the master output stays silent [then] the result says not audible and why, [else stop]."""
    with _room(tmp_path, {"1": _PLAYING}, rms=0.0) as (rig, page):
        result = rig.run_tool("deck_play", {"deck": 1})
    assert len(page.orders) == 1
    assert result["room"]["audible"] is False
    assert "deck 1" in result["room"]["audible_reason"]


@pytest.mark.usefixtures("fast")
def test_t03_t16_auto_dj_on_reads_back_unarmed(tmp_path: Path) -> None:
    """[if] Auto DJ is switched on and the next mix is not armed [then] the result says so, [else stop]."""
    with _room(tmp_path, {"1": _PLAYING}, rms=0.2, armed=False) as (rig, _page):
        result = rig.run_tool("autoplay_set", {"enabled": True})
    assert result["room"]["audible"] is True
    assert result["room"]["next_transition_armed"] is False
    assert result["room"]["decks"]["1"]["remaining_ms"] == 180_000


@pytest.mark.usefixtures("fast")
def test_t15_command_play_carries_the_read_back(tmp_path: Path) -> None:
    """[if] OJ plays through command [then] the result carries the room, and a non-audio command does not, [else stop]."""
    with _room(tmp_path, {"1": {**_PLAYING, "playing": False}}, rms=0.2) as (rig, _page):
        played = rig.run_tool("command", {"verb": "play 1"})
        moved = rig.run_tool("command", {"verb": "fader 1 0.5"})
    assert played["room"]["audible"] is True
    assert "room" not in moved


def test_prompt_rule_rides_with_the_room_tool() -> None:
    """[if] room_read is offered [then] the prompt forbids claiming music without a result saying so, [else stop]."""
    assert readback.ROOM_TRUTH_PROMPT in system_prompt([], ALL_TOOLS)
    assert readback.ROOM_TRUTH_PROMPT not in system_prompt([], [t for t in ALL_TOOLS if t.name != "room_read"])
