"""OJ duties: OJ keeps a set it started playing after its reply ends (OJ-16261b).

Pure tests drive ``duties.assess`` and its helpers with no I/O. The live tests
run the real engine on loopback with a scripted performance page that
publishes the UI mirror and answers ``/api/v1/commands`` orders the way the
page does (load, fader, crossfader, play), so the duty's whole read, judge
and act path runs through the same public routes as in the app. No model is
configured: every test also proves the duty makes zero model calls.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.engine_core.assistant import duties as du
from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.api import ALL_TOOLS
from apps.engine_core.assistant.api import router as assistant_router
from apps.engine_core.assistant.approval_modes import group_of_tool
from apps.engine_core.assistant.duties_api import router as duties_router
from apps.engine_core.assistant.plan_api import router as plan_router
from tests.engine_core.oj_tool_rig import OjRig, SeedTrack, oj_rig

SET = ("t-1", "t-2", "t-3")
TRACKS = tuple(SeedTrack(sid, f"Song {n}", "Artist", bpm=124.0, duration_ms=300_000) for n, sid in enumerate(SET, 1))
FAST_S = 0.15


# ----- pure core ------------------------------------------------------------------
def _deck(n: int, sid: str | None = None, *, playing: bool = False, ms: float | None = None) -> du.DeckView:
    return du.DeckView(n, sid, playing, playing, ms, None, False)


def _snap(*decks: du.DeckView, enabled: bool = True, armed: bool = False) -> du.Snapshot:
    by = {d.deck: d for d in decks}
    for n in du.DECKS:
        by.setdefault(n, _deck(n))
    return du.Snapshot(by, enabled, armed, {1: "A", 2: "B", 3: "A", 4: "B"})


def _assess(snap: du.Snapshot, current: str | None, *, silent_s: float = 0.0, hands: bool = False) -> du.Verdict:
    return du.assess(
        snap=snap,
        track_ids=SET,
        current_id=current,
        played=set(),
        silent_for_s=silent_s,
        durations_ms={sid: 300_000.0 for sid in SET},
        hands_off=hands,
    )


@pytest.mark.requirement("OJ-16261b")
def test_silence_with_set_tracks_left_is_a_fault_naming_the_next_track() -> None:
    """[if] the music stops mid-set [then] the duty must name the next set track to start, [else stop]."""
    verdict = _assess(_snap(_deck(1, "t-1")), "t-1", silent_s=3.0)
    assert (verdict.kind, verdict.next_id) == ("silent", "t-2")


@pytest.mark.requirement("OJ-16261b")
def test_a_short_gap_and_his_own_pause_are_not_faults() -> None:
    """[if] a hand-over gap or his pause counts as silence [then] the duty fights him or double-starts, [else stop]."""
    assert _assess(_snap(_deck(1, "t-1")), "t-1", silent_s=0.5).kind == "ok"
    assert _assess(_snap(_deck(1, "t-1")), "t-1", silent_s=30.0, hands=True).kind == "hands"


@pytest.mark.requirement("OJ-16261b")
def test_near_the_end_with_nothing_armed_is_a_fault_but_armed_is_fine() -> None:
    """[if] nothing is armed 20 s before the end [then] the duty must ready the next track, [else stop]."""
    near = _deck(1, "t-1", playing=True, ms=290_000)
    assert _assess(_snap(near), "t-1").kind == "unarmed"
    assert _assess(_snap(near, armed=True), "t-1").kind == "ok"
    assert _assess(_snap(_deck(1, "t-1", playing=True, ms=60_000)), "t-1").kind == "ok"


@pytest.mark.requirement("OJ-16261b")
def test_the_set_is_done_after_its_last_track() -> None:
    """[if] the duty keeps going after the last track [then] it plays tracks outside the set, [else stop]."""
    assert _assess(_snap(_deck(1, "t-3")), "t-3", silent_s=10.0).kind == "set_done"
    played_on = _snap(_deck(1, "t-3"), _deck(2, "other", playing=True, ms=1_000))
    assert _assess(played_on, "t-3").kind == "set_done"


@pytest.mark.requirement("OJ-16261b")
def test_auto_dj_owns_the_decks_until_it_misses_its_window() -> None:
    """[if] the duty loads while Auto DJ is about to [then] two loaders fight over the decks, [else stop]."""
    in_auto_window = _deck(1, "t-1", playing=True, ms=300_000 - 15_000)
    assert _assess(_snap(in_auto_window, enabled=True), "t-1").kind == "ok"
    assert _assess(_snap(in_auto_window, enabled=False), "t-1").kind == "unarmed"
    missed = _deck(1, "t-1", playing=True, ms=300_000 - 8_000)
    assert _assess(_snap(missed, enabled=True), "t-1").kind == "unarmed"


@pytest.mark.requirement("OJ-16261b")
def test_a_free_deck_is_never_one_the_room_hears() -> None:
    """[if] the duty loads onto a playing deck [then] it cuts off what the room hears, [else stop]."""
    snap = _snap(_deck(1, "t-1", playing=True), _deck(2, "x"), _deck(3, None))
    assert du.pick_free_deck(snap, None) == 3
    full = _snap(*(_deck(n, "x", playing=True) for n in du.DECKS))
    assert du.pick_free_deck(full, None) is None


@pytest.mark.requirement("OJ-16261b")
def test_starting_a_track_needs_decks_and_playback_ticked() -> None:
    """[if] an unticked group lets the duty act [then] approvals mean nothing for duties, [else stop]."""
    orders = du.start_orders(2, "t-2", "B", load=True)
    assert orders == [["load", "2", "t-2"], ["fader", "2", "1"], ["crossfader", "1"], ["play", "2"]]
    assert du.missing_groups(orders, {"playback"}) == ["decks"]
    assert du.missing_groups(orders, {"playback", "decks"}) == []


@pytest.mark.requirement("OJ-16261b")
def test_duty_tools_are_registered_and_placed() -> None:
    """[if] set_run is unplaced or duty_list asks [then] OJ cannot run a set unasked or read its duty, [else stop]."""
    names = {spec.name: spec for spec in ALL_TOOLS}
    assert names["set_run"].gate == "confirm" and group_of_tool("set_run") == "transitions"
    assert names["duty_cancel"].gate == "confirm" and group_of_tool("duty_cancel") == "transitions"
    assert names["duty_list"].gate == "read" and group_of_tool("duty_list") is None


@pytest.mark.requirement("OJ-17088")
def test_duty_list_schema_allows_an_optional_scoped_read() -> None:
    """[if] duty_list receives a duty id [then] its schema permits a scoped read, [else stop]."""
    tool = next(spec for spec in ALL_TOOLS if spec.name == "duty_list")
    assert tool.parameters["properties"]["duty_id"]["type"] == "string"
    assert tool.parameters["required"] == []
    assert "duty_id" in tool.description


# ----- a scripted performance page ------------------------------------------------
@dataclass
class SimDeck:
    stable_id: str | None = None
    playing: bool = False
    position_ms: float = 0.0
    stop_seq: int = 0
    user_pause: bool = False


@dataclass
class SimPage:
    """Publishes the mirror every 50 ms and carries out the orders it claims, as the page does."""

    base: str
    decks: dict[int, SimDeck] = field(default_factory=lambda: {n: SimDeck() for n in du.DECKS})
    autoplay_enabled: bool = True
    autoplay_armed: bool = False
    crossfader: float = 0.5
    faders: dict[int, float] = field(default_factory=lambda: dict.fromkeys(du.DECKS, 0.0))
    orders: list[dict[str, Any]] = field(default_factory=list)
    closed: bool = False
    #: Answer every order as failed, as a page whose deck cannot load does.
    fail: bool = False
    _stop: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def document(self) -> dict[str, Any]:
        with self._lock:
            decks = {
                str(n): {
                    "stable_id": d.stable_id,
                    "playing": d.playing,
                    "audible": d.playing,
                    "position": {"ms": d.position_ms},
                    "last_stop": {"seq": d.stop_seq, "user_pause": d.user_pause, "cause": "test"},
                }
                for n, d in self.decks.items()
            }
            channels = {str(n): {"assign": "A" if n % 2 else "B", "fader": self.faders[n]} for n in du.DECKS}
            return {
                "client_open": True,
                "decks": decks,
                "autoplay_enabled": self.autoplay_enabled,
                "autoplay_armed": self.autoplay_armed,
                "autoplay_disarm_reason": None
                if self.autoplay_armed
                else ("no-deck-playing" if self.autoplay_enabled else "disabled"),
                "mixer": {"crossfader": self.crossfader, "channels": channels},
            }

    def stop(self, deck: int, *, user: bool) -> None:
        with self._lock:
            d = self.decks[deck]
            d.playing, d.stop_seq, d.user_pause = False, d.stop_seq + 1, user

    def apply(self, order: dict[str, Any]) -> None:
        step = order["payload"]
        with self._lock:
            kind = step["type"]
            if kind == "load":
                self.decks[step["deck"]] = SimDeck(
                    stable_id=step["stable_id"], stop_seq=self.decks[step["deck"]].stop_seq
                )
            elif kind == "play":
                self.decks[step["deck"]].playing = step["playing"]
            elif kind == "fader":
                self.faders[step["deck"]] = step["value"]
            elif kind == "crossfader":
                self.crossfader = step["value"]
            elif kind == "autoplay":
                self.autoplay_enabled = step["enabled"]

    def publish(self) -> None:
        response = httpx.put(f"{self.base}/api/v1/state/ui-mirror", json=self.document())
        assert response.status_code == 202, response.text

    def close(self) -> None:
        """The window reloads: the page stops publishing and its mirror goes away."""
        self.closed = True
        httpx.put(f"{self.base}/api/v1/state/ui-mirror", json={"client_open": False})

    def reopen(self) -> None:
        self.closed = False

    def _loop(self) -> None:
        with httpx.Client(base_url=self.base, timeout=10.0) as client:
            while not self._stop.is_set():
                if self.closed:
                    time.sleep(0.05)
                    continue
                client.put("/api/v1/state/ui-mirror", json=self.document())
                claimed = client.get("/api/v1/commands/next", params={"wait_ms": 50}).json()
                if claimed is None:
                    continue
                self.orders.append(claimed)
                if not self.fail:
                    self.apply(claimed)
                step = {"status": "failed", "error": "test"} if self.fail else {"status": "succeeded"}
                client.post(
                    f"/api/v1/commands/{claimed['id']}/result",
                    json={"steps": [step], "mirror_delta": {"changed": {}}},
                )

    @contextmanager
    def open(self) -> Iterator[SimPage]:
        self.publish()
        thread = threading.Thread(target=self._loop, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self._stop.set()
            thread.join(timeout=5.0)

    def kinds(self) -> list[str]:
        return [o["payload"]["type"] for o in self.orders]


@contextmanager
def live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ticked: list[str]) -> Iterator[tuple[str, SimPage]]:
    monkeypatch.setattr(du, "CHECK_INTERVAL_S", FAST_S)
    monkeypatch.setattr(du, "DUTIES", du.Duties())
    monkeypatch.setattr("apps.engine_core.assistant.duties_api.DUTIES", du.DUTIES)
    with oj_rig(tmp_path, TRACKS, extra_routers=(assistant_router, duties_router, plan_router)) as rig:
        httpx.put(f"{rig.base_url}/api/v1/assistant/approval-modes", json={"preapproved": ticked}).raise_for_status()
        page = SimPage(rig.base_url)
        try:
            with page.open():
                yield rig.base_url, page
        finally:
            du.DUTIES.stop_all()


def _start(base: str, **extra: Any) -> dict[str, Any]:
    body = {"title": '"Test set"', "track_ids": list(SET), "playlist_id": "p", **extra}
    response = httpx.post(f"{base}/api/v1/assistant/duties", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _until(predicate: Any, timeout_s: float = 4.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("condition not met in time")


def _duty(base: str, duty_id: str) -> dict[str, Any]:
    return httpx.get(f"{base}/api/v1/assistant/duties/{duty_id}").json()


ALL = ["playback", "decks", "transitions", "library", "view"]


@pytest.mark.requirement("OJ-16261b")
def test_when_the_music_stops_the_duty_starts_the_next_set_track_within_seconds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] Auto DJ halts and the track ends [then] the room hears silence until he notices, [else stop]."""
    with live(tmp_path, monkeypatch, ALL) as (base, page):
        page.decks[1] = SimDeck("t-1", playing=True, position_ms=10_000)
        duty = _start(base, current_id="t-1")
        time.sleep(FAST_S * 3)
        stopped_at = time.monotonic()
        page.stop(1, user=False)
        _until(lambda: any(d.playing and d.stable_id == "t-2" for d in page.decks.values()))
        reaction_s = time.monotonic() - stopped_at
        assert reaction_s < du.SILENCE_GRACE_S + 2.0
        started = next(n for n, d in page.decks.items() if d.stable_id == "t-2")
        assert started != 1 and page.faders[started] == 1.0
        assert page.crossfader == (0.0 if started % 2 else 1.0)
        read = _duty(base, duty["id"])
        assert read["actions"] == 1 and read["model_calls"] == 0 and read["state"] == "live"
        assert "started track 2" in read["events"][-1]["text"]


@pytest.mark.requirement("OJ-16261b")
def test_his_pause_is_left_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the duty restarts a deck he paused [then] it fights his hands, [else stop]."""
    with live(tmp_path, monkeypatch, ALL) as (base, page):
        page.decks[1] = SimDeck("t-1", playing=True, position_ms=10_000)
        duty = _start(base, current_id="t-1")
        time.sleep(FAST_S * 3)
        page.stop(1, user=True)
        time.sleep(du.SILENCE_GRACE_S + FAST_S * 4)
        assert page.kinds() == []
        read = _duty(base, duty["id"])
        assert read["hands_off"] is True and read["state"] == "live"


@pytest.mark.requirement("OJ-16261b")
@pytest.mark.parametrize(("ticked", "watch_only"), [(["playback", "transitions"], False), (ALL, True)])
def test_unticked_or_held_the_duty_only_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ticked: list[str], watch_only: bool
) -> None:
    """[if] the duty acts with Loading decks unticked or under hold [then] approvals and hold are bypassed, [else stop]."""
    with live(tmp_path, monkeypatch, ticked) as (base, page):
        page.decks[1] = SimDeck("t-1", playing=True, position_ms=10_000)
        duty = _start(base, current_id="t-1", watch_only=watch_only)
        time.sleep(FAST_S * 3)
        page.stop(1, user=False)
        _until(lambda: _duty(base, duty["id"])["events"][-1]["kind"] in ("needs_approval", "held"))
        assert page.kinds() == []


@pytest.mark.requirement("OJ-16261b")
def test_nothing_armed_near_the_end_readies_and_starts_the_next_track_without_a_gap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] nothing is armed as a set track ends [then] the set stops at that track's end, [else stop]."""
    with live(tmp_path, monkeypatch, ALL) as (base, page):
        page.decks[1] = SimDeck("t-1", playing=True, position_ms=299_000)
        duty = _start(base, current_id="t-1")
        _until(lambda: any(d.stable_id == "t-2" and d.playing for d in page.decks.values()))
        assert page.kinds()[:1] == ["load"] and page.decks[1].playing is True
        # t-1 stays frozen near its end, so a later tick can stage t-3 and append
        # another "staged" after "acted". Assert first-staged-before-first-acted,
        # not that those two kinds are the last events.
        _until(lambda: {"staged", "acted"} <= {e["kind"] for e in _duty(base, duty["id"])["events"]})
        events = [e["kind"] for e in _duty(base, duty["id"])["events"]]
        assert events.index("staged") < events.index("acted")


@pytest.mark.requirement("OJ-16261b")
def test_the_duty_ends_with_the_set_and_on_cancel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a finished or cancelled duty keeps acting [then] 'stop' does not stop OJ, [else stop]."""
    with live(tmp_path, monkeypatch, ALL) as (base, page):
        page.decks[1] = SimDeck("t-3", playing=True, position_ms=10_000)
        done = _start(base, current_id="t-3")
        time.sleep(FAST_S * 3)
        page.stop(1, user=False)
        _until(lambda: _duty(base, done["id"])["state"] == "ended")
        page.decks[1] = SimDeck("t-1", playing=True, position_ms=10_000)
        live_duty = _start(base, current_id="t-1")
        cancelled = httpx.post(
            f"{base}/api/v1/assistant/duties/{live_duty['id']}/cancel", json={"reason": "I'll take it"}
        )
        assert cancelled.json()["state"] == "cancelled"
        page.stop(1, user=False)
        time.sleep(du.SILENCE_GRACE_S + FAST_S * 4)
        assert page.kinds() == []
        listed = httpx.get(f"{base}/api/v1/assistant/duties", params={"live": True}).json()
        assert listed == {"duties": []}


@pytest.mark.requirement("OJ-17088")
def test_duty_list_reads_only_its_target_through_the_real_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a scoped duty ends or is cancelled [then] its read names that state alone, [else stop]."""
    with live(tmp_path, monkeypatch, ALL) as (base, page):
        caller = OjRig(base_url=base)
        page.decks[1] = SimDeck("t-3", playing=True, position_ms=10_000)
        done = _start(base, current_id="t-3", watch_only=True)
        read = caller.run_tool("duty_list", {"duty_id": done["id"]})
        assert read["id"] == done["id"] and read["state"] == "live"
        assert "duties" not in read and read["watch_only"] is True
        time.sleep(FAST_S * 3)
        page.stop(1, user=False)
        _until(lambda: _duty(base, done["id"])["state"] == "ended")
        assert caller.run_tool("duty_list", {"duty_id": done["id"]})["state"] == "ended"
        other = _start(base, watch_only=True)
        cancelled = httpx.post(f"{base}/api/v1/assistant/duties/{other['id']}/cancel", json={"reason": "taking over"})
        cancelled.raise_for_status()
        scoped = caller.run_tool("duty_list", {"duty_id": other["id"]})
        assert (scoped["id"], scoped["state"], scoped["ended_reason"]) == (other["id"], "cancelled", "taking over")
        direct = httpx.get(f"{base}/api/v1/assistant/duties?live=false")
        direct.raise_for_status()
        assert caller.run_tool("duty_list", {}) == direct.json()
        assert [duty["id"] for duty in direct.json()["duties"]] == [done["id"], other["id"]]
        assert page.orders == []


@pytest.mark.requirement("OJ-17088")
@pytest.mark.parametrize("duty_id", ["", " ", 42, False])
def test_duty_list_rejects_invalid_scoped_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, duty_id: object) -> None:
    """[if] a scoped duty id is blank or not text [then] it fails invalid_arguments, [else stop]."""
    with live(tmp_path, monkeypatch, ALL) as (base, page):
        with pytest.raises(ToolFailure) as caught:
            OjRig(base_url=base).run_tool("duty_list", {"duty_id": duty_id})
        assert caught.value.code == "invalid_arguments"
        assert page.orders == []


@pytest.mark.requirement("OJ-16261b")
def test_set_run_starts_the_set_audibly_with_auto_dj_on_and_hands_over_to_a_duty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] OJ says a set is running without reading it back [then] it claims music that is not playing, [else stop]."""
    with live(tmp_path, monkeypatch, ALL) as (base, page):
        page.autoplay_enabled = False
        playlist = httpx.post(f"{base}/api/v1/playlists", json={"name": "Set list"}).json()
        pid = playlist["playlist_id"]
        httpx.post(f"{base}/api/v1/playlists/{pid}/items:add", json={"stable_ids": list(SET)}).raise_for_status()
        result = OjRig(base_url=base).run_tool("set_run", {"playlist_id": pid})
        assert result["running"] is True and result["checks"] == {"playing": True, "autoplay_on": True}
        assert page.kinds() == ["browser_select_playlist", "autoplay", "load", "fader", "crossfader", "play"]
        assert httpx.get(f"{base}/api/v1/ui-prefs").json()["auto_play_enforce_order"] is True
        deck = result["started_deck"]
        assert page.decks[deck].stable_id == "t-1" and page.decks[deck].playing
        assert _duty(base, result["duty"]["id"])["state"] == "live"


@pytest.mark.requirement("OJ-16261b")
def test_a_reloaded_page_gets_auto_dj_back_and_the_set_resumes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a reload mid-set leaves the duty saying watching [then] the set stays silent with no one acting, [else stop]."""
    with live(tmp_path, monkeypatch, ALL) as (base, page):
        page.decks[1] = SimDeck("t-1", playing=True, position_ms=10_000)
        duty = _start(base, current_id="t-1")
        time.sleep(FAST_S * 3)
        page.close()
        _until(lambda: _duty(base, duty["id"])["page_open"] is False)
        assert "player page is closed" in _duty(base, duty["id"])["line"]
        page.decks = {n: SimDeck() for n in du.DECKS}
        page.autoplay_enabled = False
        page.reopen()
        _until(lambda: page.autoplay_enabled and any(d.playing for d in page.decks.values()), timeout_s=6.0)
        assert next(d for d in page.decks.values() if d.playing).stable_id == "t-2"
        assert _duty(base, duty["id"])["page_open"] is True


@pytest.mark.requirement("OJ-16261b")
def test_a_failed_start_is_not_retried_blindly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a failing start is retried every tick [then] the duty hammers the page with loads, [else stop]."""
    with live(tmp_path, monkeypatch, ALL) as (base, page):
        page.fail = True
        page.decks[1] = SimDeck("t-1", playing=True, position_ms=10_000)
        duty = _start(base, current_id="t-1")
        time.sleep(FAST_S * 3)
        page.stop(1, user=False)
        _until(lambda: _duty(base, duty["id"])["events"][-1]["kind"] == "act_failed")
        time.sleep(FAST_S * 10)
        assert page.kinds().count("load") == 1
