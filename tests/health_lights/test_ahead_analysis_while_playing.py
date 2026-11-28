"""While a deck plays, the drain grids only the set's next tracks (NATIVE-5886).

Silver, Wed 7 Oct 2026 16:11:29Z: AutoPlay refused a master handover because
its next-up track had no beatgrid, and the drain had been ``paused_playing``
for the whole session, so it never would have one. Now, while a deck plays,
the drain fills beatgrid and key for AutoPlay's next-up and the deck tracks,
one track per run, holds off on any new xrun, and leaves the library alone.

Regression lines:
  - if the next-up track gets no beatgrid/key while a deck plays then broken
  - if any other track, or loudness/waveform, runs while a deck plays then broken
  - if a new xrun does not hold while-playing work for XRUN_COOLDOWN_S then broken
  - if an xrun during an in-flight priority call waits out the queue timeout then broken
  - if one failing next-up track closes the lane or is retried every tick then broken

[if] a deck plays [then] only next-up and deck tracks get beatgrid/key, [else stop].
"""
from __future__ import annotations

import errno
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import psutil
import pytest

from apps.analysis import queue_store
from apps.shared import events as shared_events
from apps.shared.state import db as state_db
from apps.webui.server import ahead_analysis as aa
from apps.webui.server import enrich_sources as es
from apps.webui.server.coverage_drain_analysis import LOAD_SETTLE_S, DeckGate
from tests.health_lights.test_ahead_analysis import World

pytestmark = pytest.mark.requirement("NATIVE-5886")

#: What the queue CLI seam returns: exit code, stdout, stderr.
QueueReply = tuple[int, str, str]
#: The lane runner ``run_lane_via_queue`` builds.
LaneRun = Callable[[str, str, list[str]], dict[str, str]]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class PlayingWorld(World):
    """A library mid-set: a deck plays, the page reports decks and an xrun counter."""

    def __init__(self, present: list[str]) -> None:
        super().__init__(present)
        self.playing = True
        self.strips = set(present)
        self.decks: list[str] = []
        self.xruns: int | None = 0
        self.clock = Clock()

    def drain(self) -> aa.AheadDrain:
        base = super().drain()
        base._src.deck_tracks_fn = lambda: list(self.decks)
        base._src.xruns_fn = lambda: self.xruns
        return aa.AheadDrain(base._src, clock=self.clock, monotonic=self.clock)


def _ticks(drain: aa.AheadDrain, n: int) -> list[str]:
    return [drain.tick() for _ in range(n)]


def _drain_with_gate(world: PlayingWorld, box: dict) -> aa.AheadDrain:
    """AheadDrain and DeckGate share the world's clock; playing_fn is the real gate."""
    src = world.drain()._src
    src.playing_fn = DeckGate(lambda: box["mirror"], clock=world.clock)
    return aa.AheadDrain(src, clock=world.clock, monotonic=world.clock)


def test_the_next_up_track_gets_beatgrid_then_key_while_a_deck_plays() -> None:
    """[if] a deck plays and next-up lacks a grid [then] its beatgrid then key run alone, [else stop]."""
    world = PlayingWorld([f"t{i}" for i in range(10)])
    drain = world.drain()
    drain.set_next_up(["t7"])
    assert _ticks(drain, 3) == ["priority:beatgrid", "priority:key", "paused_playing"]
    assert world.lane_runs == [("beatgrid", ["t7"]), ("key", ["t7"])]


def test_without_a_next_up_or_deck_track_playing_runs_nothing() -> None:
    """[if] a deck plays and nothing is named [then] no lane runs for the library, [else stop]."""
    world = PlayingWorld([f"t{i}" for i in range(10)])
    drain = world.drain()
    assert _ticks(drain, 5) == ["paused_playing"] * 5
    assert world.lane_runs == []


def test_only_named_tracks_and_only_beatgrid_key_run_while_playing() -> None:
    """[if] next-up and a deck track are named [then] nothing else and no cheap lane runs, [else stop]."""
    world = PlayingWorld([f"t{i}" for i in range(10)])
    world.decks = ["t2"]
    drain = world.drain()
    drain.set_next_up(["t5"])
    _ticks(drain, 8)
    assert {sid for _lane, ids in world.lane_runs for sid in ids} == {"t5", "t2"}
    assert {lane for lane, _ids in world.lane_runs} == set(aa.PLAYING_LANES)
    assert world.lane_runs[0] == ("beatgrid", ["t5"]), "next-up goes before a deck track"
    assert all(len(ids) == 1 for _lane, ids in world.lane_runs), "one track per run while playing"


def test_a_new_xrun_holds_while_playing_work_for_the_cooldown() -> None:
    """[if] the xrun counter rises [then] nothing runs until XRUN_COOLDOWN_S passes, [else stop]."""
    world = PlayingWorld(["a", "b"])
    drain = world.drain()
    assert drain.tick() == "paused_playing"  # the baseline is read, never a hold by itself
    world.xruns = 2
    drain.set_next_up(["b"])
    assert drain.tick() == aa.PAUSED_XRUN_STATE
    world.clock.now += aa.XRUN_COOLDOWN_S - 1
    assert drain.tick() == aa.PAUSED_XRUN_STATE
    assert world.lane_runs == []
    world.clock.now += 2
    assert drain.tick() == "priority:beatgrid"
    assert drain.coverage()["while_playing"] == {"next_up": ["b"], "xrun_hold_s": 0.0}


def test_an_xrun_counter_that_goes_back_holds_like_a_rise() -> None:
    """[if] the counter drops (a new page session) [then] while-playing work holds for the cooldown, [else stop].

    A reload or a mirror leadership move restarts the page's session counter
    at zero, so an xrun the new page had before this sample reads as a drop,
    not a rise (Codex P1 on #5886). The tail is the control: once rebaselined
    on the new session, a flat counter runs work again.
    """
    world = PlayingWorld(["a", "b"])
    world.xruns = 5
    drain = world.drain()
    assert drain.tick() == "paused_playing"
    world.xruns = 1
    drain.set_next_up(["b"])
    assert drain.tick() == aa.PAUSED_XRUN_STATE, "if a new page session's counter is trusted at once then broken"
    world.clock.now += aa.XRUN_COOLDOWN_S - 1
    assert drain.tick() == aa.PAUSED_XRUN_STATE
    assert world.lane_runs == []
    world.clock.now += 2
    assert drain.tick() == "priority:beatgrid", "the new session's flat count is a baseline, not a hold forever"


def test_a_wall_clock_jump_does_not_end_the_xrun_hold() -> None:
    """[if] wall time jumps an hour mid-hold [then] the xrun hold still runs on, [else stop]."""
    world, wall = PlayingWorld(["a", "b"]), Clock()
    base = world.drain()
    drain = aa.AheadDrain(base._src, clock=wall, monotonic=world.clock)
    assert drain.tick() == "paused_playing"
    world.xruns = 1
    drain.set_next_up(["b"])
    assert drain.tick() == aa.PAUSED_XRUN_STATE
    wall.now += 3600.0
    assert drain.tick() == aa.PAUSED_XRUN_STATE
    assert drain.coverage()["while_playing"]["xrun_hold_s"] == aa.XRUN_COOLDOWN_S
    assert world.lane_runs == []


@pytest.mark.parametrize(("in_grace", "held"), [([0, 3], True), ([3], True), ([0, 0], False)])
def test_xruns_during_the_boot_grace_hold_the_first_while_playing_tick(
    in_grace: list[int], held: bool
) -> None:
    """[if] xruns come during the boot grace [then] the first tick after it holds, [else stop]."""
    world = PlayingWorld(["a", "b"])
    drain = aa.AheadDrain(world.drain()._src, clock=world.clock, monotonic=world.clock, startup_grace_s=aa.STARTUP_GRACE_S)
    for count in in_grace:
        world.xruns = count
        assert drain.tick() == aa.STARTUP_GRACE_STATE
    drain.index_served()
    drain.set_next_up(["b"])
    if not held:
        assert drain.tick() == "priority:beatgrid", "a flat counter in the grace holds nothing"
        return
    assert drain.tick() == aa.PAUSED_XRUN_STATE
    world.clock.now += aa.XRUN_COOLDOWN_S + 1
    assert drain.tick() == "priority:beatgrid"
    assert world.lane_runs == [("beatgrid", ["b"])]


@pytest.mark.parametrize("wired", [True, False])
def test_no_xrun_counter_while_playing_runs_no_while_playing_work(
    wired: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] a deck plays and no xrun counter is reported [then] no next-up work runs, [else stop].

    ``wired`` False is a drain with no counter source at all. True is a source
    that reports none. Both are a blind guard, and neither is a counter at zero.
    """
    world = PlayingWorld(["a", "b"])
    world.xruns = None
    drain = world.drain()
    if not wired:
        drain._src.xruns_fn = None
    drain.set_next_up(["b"])
    with caplog.at_level("INFO", logger=aa.log.name):
        assert _ticks(drain, 3) == [aa.PAUSED_NO_XRUN_COUNTER_STATE] * 3
        assert world.lane_runs == [], "if a blind xrun guard lets while-playing work run then broken"
        held = [r for r in caplog.records if "no xrun counter" in r.getMessage()]
        assert len(held) == 1, f"if the hold is logged every tick, or never, then broken: {len(held)}"
        if wired:
            # The counter comes back flat: the feature must work again, and say so once.
            world.xruns = 0
            assert _ticks(drain, 2) == ["priority:beatgrid", "priority:key"]
            back = [r for r in caplog.records if "xrun counter again" in r.getMessage()]
            assert len(back) == 1, f"if the return is logged every tick, or never, then broken: {len(back)}"


def test_a_present_flat_xrun_counter_lets_while_playing_work_run() -> None:
    """[if] the counter is present and does not rise [then] next-up work runs every tick, [else stop].

    Control for the test above: a guard that held whenever it could not PROVE
    quiet would turn the whole feature off.
    """
    world = PlayingWorld(["a", "b"])
    world.xruns = 7
    drain = world.drain()
    drain.set_next_up(["b"])
    assert _ticks(drain, 3) == ["priority:beatgrid", "priority:key", "paused_playing"]
    assert world.lane_runs == [("beatgrid", ["b"]), ("key", ["b"])]


def test_no_xrun_counter_with_nothing_to_run_reads_as_plain_playback() -> None:
    """[if] no counter is reported and no track is named [then] the state is paused_playing, [else stop]."""
    world = PlayingWorld(["a", "b"])
    world.xruns = None
    assert _ticks(world.drain(), 2) == ["paused_playing"] * 2


def test_an_xrun_counter_that_goes_missing_mid_run_stops_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the counter disappears during a while-playing run [then] the run is abandoned, [else stop]."""
    calls: list[str] = []
    count: list[int | None] = [1]

    def queue_cli(args: list[str], db: str, abandon: object = None) -> tuple[int, str, str]:
        calls.append(args[0])
        if args[0] == "enqueue":
            count[0] = None
            return 0, '{"batch_id": "batch-1"}', ""
        return {"cancel": (0, "", ""), "progress": (0, '{"items": [{"stable_id": "s1", "state": "cancelled"}]}', "")}[args[0]]

    monkeypatch.setattr(aa, "_queue_cli", queue_cli)
    run = aa.run_lane_via_queue(
        "unused.db", lambda: sqlite3.connect(":memory:"), xruns_fn=lambda: count[0], baseline_fn=lambda: 1
    )
    assert run("beatgrid", "own_beatgrid.backfill", ["s1"]) == {}, "an abandoned track must not be failed"
    assert calls == ["enqueue", "cancel", "progress"], f"if the analyzer starts with the guard blind then broken: {calls}"


@pytest.mark.parametrize("now", [0, 3])
def test_an_xrun_counter_that_goes_back_mid_run_stops_the_run(monkeypatch: pytest.MonkeyPatch, now: int) -> None:
    """[if] the counter drops below the run's baseline during a while-playing run [then] the run is abandoned, [else stop]."""
    calls: list[str] = []
    count: list[int | None] = [4]

    def queue_cli(args: list[str], db: str, abandon: object = None) -> tuple[int, str, str]:
        calls.append(args[0])
        if args[0] == "enqueue":
            count[0] = now
            return 0, '{"batch_id": "batch-1"}', ""
        return {"cancel": (0, "", ""), "progress": (0, '{"items": [{"stable_id": "s1", "state": "cancelled"}]}', "")}[args[0]]

    monkeypatch.setattr(aa, "_queue_cli", queue_cli)
    run = aa.run_lane_via_queue(
        "unused.db", lambda: sqlite3.connect(":memory:"), xruns_fn=lambda: count[0], baseline_fn=lambda: 4
    )
    assert run("beatgrid", "own_beatgrid.backfill", ["s1"]) == {}, "an abandoned track must not be failed"
    assert calls == ["enqueue", "cancel", "progress"], f"if a new page session leaves the run going then broken: {calls}"


def test_a_failing_next_up_fails_alone_and_is_not_retried() -> None:
    """[if] the next-up track fails [then] that track fails, the lane stays open, [else stop]."""
    world = PlayingWorld(["a", "b"])
    world.lane_error = "TrackUnreadable: corrupt frame"
    drain = world.drain()
    drain.set_next_up(["b"])
    assert _ticks(drain, 4) == ["priority:beatgrid", "priority:key", "paused_playing", "paused_playing"]
    assert "beatgrid" not in drain._status.unavailable and "key" not in drain._status.unavailable


def test_next_up_is_capped_and_deduplicated() -> None:
    """[if] AutoPlay names many tracks [then] only the first NEXT_UP_MAX distinct ones are kept, [else stop]."""
    drain = PlayingWorld(["a"]).drain()
    kept = drain.set_next_up(["x", "x", *[f"n{i}" for i in range(10)]])
    assert kept == ["x", *[f"n{i}" for i in range(aa.NEXT_UP_MAX - 1)]]


def test_idle_drain_is_unchanged_once_playback_stops() -> None:
    """[if] playback stops [then] the library-wide drain resumes, [else stop]."""
    world = PlayingWorld(["a", "b"])
    drain = world.drain()
    drain.set_next_up(["b"])
    _ticks(drain, 3)
    world.playing = False
    assert drain.tick() == "ran:loudness"


@pytest.mark.parametrize(
    "state", ["priority:beatgrid", aa.PAUSED_XRUN_STATE, aa.PAUSED_NO_XRUN_COUNTER_STATE]
)
def test_while_playing_states_read_as_paused_for_the_library(state: str) -> None:
    """[if] only next-up work runs [then] every lane reports paused_playing with the reason, [else stop]."""
    lanes = {lane: {"total": 2, "missing": 2} for lane, _b in aa.LANE_ORDER}
    out = es.lane_drain_states(state, lanes, [lane for lane, _b in aa.LANE_ORDER])
    assert {v["state"] for v in out.values()} == {"paused_playing"}
    assert {v["reason"] for v in out.values()} == {state}


def _armed(xruns: int) -> dict[str, object]:
    """The sentinel a page publishes while its detector is armed and has not failed."""
    return {"xruns": xruns, "detector": aa.XRUN_DETECTOR_ARMED}


def test_mirror_readers_take_decks_and_xruns_and_never_invent_them() -> None:
    """[if] the mirror lacks decks or an xrun counter [then] none is reported, [else stop]."""
    mirror = {"decks": {"1": {"stable_id": "a", "playing": True}, "2": {"playing": False}}, "xrun_sentinel": _armed(3)}
    assert aa.mirror_deck_tracks(mirror) == ["a"]
    assert aa.mirror_xruns(mirror, age_s=0.0) == 3
    assert aa.mirror_deck_tracks(None) == [] and aa.mirror_xruns(None, age_s=0.0) is None
    assert aa.mirror_deck_tracks({"decks": {"1": {"stable_id": None}}}) == []
    # Absent is the only reading of "no counter": no sentinel, or one without xruns.
    assert aa.mirror_xruns({}, age_s=0.0) is None and aa.mirror_xruns({"xrun_sentinel": None}, age_s=0.0) is None
    assert aa.mirror_xruns({"xrun_sentinel": {}}, age_s=0.0) is None
    assert aa.mirror_xruns({"xrun_sentinel": _armed(0)}, age_s=0.0) == 0


@pytest.mark.parametrize("detector", ["failed", "unarmed"])
def test_a_detector_that_is_not_armed_is_no_counter(detector: str) -> None:
    """[if] the page says its xrun detector is not armed [then] its count is not a counter, [else stop].

    A failed or never-installed detector keeps publishing its last count, zero
    included. That number cannot rise, so it guards nothing.
    """
    sentinel = {"xruns": 0, "detector": detector}
    assert aa.mirror_xruns({"xrun_sentinel": sentinel}, age_s=0.0) is None, (
        f"if a {detector} detector's count is read as a live counter then broken"
    )


def test_a_page_that_reports_no_detector_state_is_no_counter() -> None:
    """[if] the sentinel carries a count and no detector state (an older page) [then] no counter, [else stop]."""
    assert aa.mirror_xruns({"xrun_sentinel": {"xruns": 0}}, age_s=0.0) is None
    assert aa.mirror_xruns({"xrun_sentinel": {"xruns": 5}}, age_s=0.0) is None


def test_the_detector_states_are_exactly_the_pages_three() -> None:
    """[if] the accepted set drifts from xrun-sentinel.ts XrunDetectorState [then] broken, [else stop]."""
    assert {"unarmed", "armed", "failed"} == aa.XRUN_DETECTOR_STATES


@pytest.mark.parametrize("detector", ["a-state-this-engine-does-not-know", "", "ARMED", "armed "])
def test_an_unknown_detector_string_is_a_contract_error_not_an_absent_counter(detector: str) -> None:
    """[if] detector is a string outside the page's three states [then] the read raises, [else stop].

    Reading an unknown state as "no counter" would turn enum drift into a
    quiet paused_no_xrun_counter instead of a visible contract break.
    """
    with pytest.raises(aa.MirrorContractError, match=r"xrun_sentinel\.detector"):
        aa.mirror_xruns({"xrun_sentinel": {"xruns": 0, "detector": detector}}, age_s=0.0)


@pytest.mark.parametrize("detector", [True, 1, None, ["armed"]])
def test_a_malformed_detector_state_is_a_contract_error(detector: object) -> None:
    """[if] detector is present and not a string [then] the read raises, [else stop]."""
    with pytest.raises(aa.MirrorContractError, match=r"xrun_sentinel\.detector"):
        aa.mirror_xruns({"xrun_sentinel": {"xruns": 0, "detector": detector}}, age_s=0.0)


def test_a_mirror_older_than_the_limit_is_no_counter() -> None:
    """[if] the mirror was received longer ago than MIRROR_MAX_AGE_S [then] no counter, [else stop].

    A page that hung stops publishing. Its last count says nothing about the
    audio thread now, and it must not read as zero new xruns.
    """
    mirror = {"xrun_sentinel": _armed(2)}
    assert aa.MIRROR_MAX_AGE_S == 10.0
    assert aa.mirror_xruns(mirror, age_s=aa.MIRROR_MAX_AGE_S + 0.001) is None
    assert aa.mirror_xruns(mirror, age_s=float("inf")) is None


def test_control_an_armed_detector_on_a_fresh_mirror_still_yields_its_count() -> None:
    """[if] a healthy, fresh mirror stops yielding its count [then] while-playing analysis never runs, [else stop].

    The overshoot of the three guards above is "never trust the counter".
    """
    mirror = {"xrun_sentinel": _armed(7)}
    assert aa.mirror_xruns(mirror, age_s=0.0) == 7
    assert aa.mirror_xruns(mirror, age_s=aa.MIRROR_MAX_AGE_S) == 7, "the limit itself is still fresh"


def test_mirror_age_is_infinite_until_a_mirror_has_been_received() -> None:
    """[if] no publish was ever stamped [then] the age is infinite, never zero, [else stop]."""
    assert aa.mirror_age_s(None, now=50.0) == float("inf")
    assert aa.mirror_age_s(40.0, now=50.0) == 10.0


@pytest.mark.parametrize("detector", ["failed", "unarmed"])
def test_a_playing_deck_with_a_dead_detector_holds_next_up_work(detector: str) -> None:
    """[if] the detector is not armed while a deck plays [then] no next-up lane runs (paused_no_xrun_counter), [else stop]."""
    world = PlayingWorld(["a", "b"])
    drain = world.drain()
    drain._src.xruns_fn = lambda: aa.mirror_xruns({"xrun_sentinel": {"xruns": 0, "detector": detector}}, age_s=0.0)
    drain.set_next_up(["b"])
    assert drain.tick() == aa.PAUSED_NO_XRUN_COUNTER_STATE
    assert world.lane_runs == [], "if a dead detector lets while-playing work run then broken"


def test_control_a_playing_deck_with_an_armed_detector_runs_next_up_work() -> None:
    """[if] an armed detector on a fresh mirror stops next-up work [then] the feature is off, [else stop]."""
    world = PlayingWorld(["a", "b"])
    drain = world.drain()
    drain._src.xruns_fn = lambda: aa.mirror_xruns({"xrun_sentinel": _armed(0)}, age_s=0.0)
    drain.set_next_up(["b"])
    assert drain.tick() == "priority:beatgrid"
    assert world.lane_runs != []


@pytest.mark.parametrize("sentinel", [{"xruns": "3"}, {"xruns": True}, {"xruns": -1}, {"xruns": 1.0}, {"xruns": None}, [3], 3])
def test_a_malformed_xrun_counter_is_a_contract_error_not_an_absent_one(sentinel: object) -> None:
    """[if] xruns is present but not a non-negative int [then] the read raises, [else stop]."""
    with pytest.raises(aa.MirrorContractError, match="xrun_sentinel"):
        aa.mirror_xruns({"xrun_sentinel": sentinel}, age_s=0.0)


@pytest.mark.parametrize("decks", [["a"], {"1": "a"}, {"1": {"stable_id": 7}}])
def test_malformed_mirror_decks_are_a_contract_error(decks: object) -> None:
    """[if] decks is present in another shape [then] the read raises, [else stop]."""
    with pytest.raises(aa.MirrorContractError, match="deck"):
        aa.mirror_deck_tracks({"decks": decks})


@pytest.mark.parametrize("xruns", ["3", True, -1, None])
def test_a_malformed_xrun_counter_never_lets_while_playing_work_run(xruns: object) -> None:
    """[if] the mirror's xruns is malformed [then] no lane runs and the tick fails, [else stop].

    Asserts what the guard DOES, and names no exception class: a head that
    reads the value as "no counter", or as a count, runs the lane and is red
    on the first assert.
    """
    world = PlayingWorld(["a", "b"])
    drain = world.drain()
    drain._src.xruns_fn = lambda: aa.mirror_xruns({"xrun_sentinel": {"xruns": xruns}}, age_s=0.0)
    drain.set_next_up(["b"])
    try:
        outcome = drain.tick()
    except RuntimeError as exc:
        outcome = f"raised: {exc}"
    assert world.lane_runs == [], f"if a malformed counter lets while-playing work run then broken ({outcome})"
    assert outcome.startswith("raised: ") and "xrun_sentinel.xruns" in outcome, outcome


def test_abandoned_idle_plan_does_not_block_playing_plan() -> None:
    """[if] idle plan times out [then] the playing tick still plans next-up, [else stop]."""
    world = PlayingWorld([f"t{i}" for i in range(10)])
    world.playing = False
    budgets = dict(aa.PHASE_BUDGETS_S)
    budgets["plan_idle"] = 0.3
    src = world.drain()._src
    first_done = True
    held = threading.Event()

    def done_fn(lane: str, _backend: str) -> set[str]:
        nonlocal first_done
        if first_done:
            first_done = False
            held.wait()
        return set(world.done[lane])

    src.done_fn = done_fn
    drain = aa.AheadDrain(src, clock=world.clock, monotonic=world.clock, phase_budgets_s=budgets)
    try:
        assert drain.tick() == "timeout:plan_idle"
        abandoned = drain._phases._abandoned["plan_idle"]
        assert not abandoned.done()

        world.playing = True
        drain.set_next_up(["t7"])
        outcome = drain.tick()
        assert outcome == "priority:beatgrid"
        assert outcome not in {"waiting:plan", "waiting:plan_idle", "waiting:plan_playing"}
    finally:
        held.set()


def test_load_settle_is_not_permission_to_analyze() -> None:
    """[if] a stopped deck just loaded [then] no lane runs until settle ends, [else stop]."""
    world = PlayingWorld([f"t{i}" for i in range(10)])
    box = {"mirror": {"decks": {"1": {"stable_id": "t0", "playing": False}}}}
    drain = _drain_with_gate(world, box)
    assert drain._src.playing_fn() is True
    world.clock.now += LOAD_SETTLE_S + 1
    assert drain._src.playing_fn() is False

    box["mirror"] = {"decks": {"1": {"stable_id": "t7", "playing": False}}}
    world.decks = ["t7"]
    drain.set_next_up(["t7"])
    assert drain.tick() == "paused_playing"
    assert world.lane_runs == []
    world.clock.now += LOAD_SETTLE_S - 1
    assert drain.tick() == "paused_playing"
    assert world.lane_runs == []

    world.clock.now += 2
    assert drain.tick() == "ran:loudness"
    box["mirror"] = {"decks": {"1": {"stable_id": "t7", "playing": True}}}
    assert drain.tick() == "priority:beatgrid"
    assert world.lane_runs[-1] == ("beatgrid", ["t7"])


def test_settle_hold_pauses_even_while_a_deck_plays() -> None:
    """[if] a deck plays during load settle [then] no lane runs until it ends, [else stop]."""
    world = PlayingWorld([f"t{i}" for i in range(10)])
    box = {"mirror": {"decks": {"1": {"stable_id": "t0", "playing": True}}}}
    drain = _drain_with_gate(world, box)
    assert drain._src.playing_fn() is True
    world.clock.now += LOAD_SETTLE_S + 1
    assert drain._src.playing_fn() is True

    box["mirror"] = {"decks": {"1": {"stable_id": "t7", "playing": True}}}
    world.decks = ["t7"]
    drain.set_next_up(["t7"])
    assert drain.tick() == "paused_playing"
    assert world.lane_runs == []
    world.clock.now += LOAD_SETTLE_S + 1
    assert drain.tick() == "priority:beatgrid"
    assert world.lane_runs == [("beatgrid", ["t7"])]


# The queue CLI resolves this class by import path and the worker pool
# unpickles it, so it has to live at module level. The runner refuses an item
# whose stored backend string is not this class's name, and enqueue stores the
# same string the run imports, so the name is that import path. analyze blocks
# until the parent kills the process: that is the in-flight priority call.
_HOLD_BACKEND = "tests.health_lights.test_ahead_analysis_while_playing:XrunHoldBackend"


class XrunHoldBackend:
    name = _HOLD_BACKEND
    version = "1"

    @classmethod
    def jit_cache_roots(cls) -> tuple[Path, ...]:
        return ()

    @classmethod
    def warm_jit_cache(cls) -> str:
        return "xrun-hold backend has no JIT cache"

    @classmethod
    def analyze(cls, path: Path, stable_id: str) -> None:
        directory = os.environ.get("AHEAD_XRUN_HOLD_DIR")
        if not directory:
            raise RuntimeError("AHEAD_XRUN_HOLD_DIR is not set")
        (Path(directory) / str(os.getpid())).write_text("up", encoding="utf-8")
        time.sleep(aa.QUEUE_TIMEOUT_S)


def _worker_running(pid: int) -> bool:
    # Every read can find the pid already gone: a worker the cleanup killed is
    # reaped by its parent (or init) at any moment, including between building
    # the handle and reading its status. That race raised NoSuchProcess here on
    # CI (job 124401983656); gone at any step is "not running".
    try:
        proc = psutil.Process(pid)
        return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _record_queue_children(monkeypatch: pytest.MonkeyPatch, db: Path) -> list[subprocess.Popen[str]]:
    """Every queue child the code under test starts against ``db``, as its own Popen handle.

    ``db`` is this test's tmp file, so a process started by anything else is
    never recorded. A live handle cannot name a reused pid: the pid is not
    released until the handle reaps it.
    """
    started: list[subprocess.Popen[str]] = []

    db_s = str(db)

    def _records_this_queue_child(args: list[str]) -> bool:
        if "apps.analysis.queue_cli" not in args:
            return False
        if "--db" in args:
            idx = args.index("--db")
            return idx + 1 < len(args) and args[idx + 1] == db_s
        return db_s in args

    class RecordingPopen(subprocess.Popen[str]):
        def __init__(self, args: list[str], **kwargs: Any) -> None:
            super().__init__(args, **kwargs)
            if _records_this_queue_child(args):
                started.append(self)

    monkeypatch.setattr(aa.subprocess, "Popen", RecordingPopen)
    return started


def _kill_recorded_trees(started: list[subprocess.Popen[str]]) -> None:
    """Kill each recorded queue child that is still running, and the workers under it.

    Nothing else is looked up or signaled: not the other children of this
    pytest process, and not a recorded child that has already exited.

    A kill only queues SIGKILL: the worker dies when the kernel next runs it,
    which on a loaded runner came after the caller's next status read
    (agbox3-7, run 41591715874). So each killed worker is waited for, as
    ``aa._stop_process_tree`` does, and a worker still up after
    ``aa.STOP_TREE_GRACE_S`` is left for the caller's assertion to catch.

    After the queue child is reaped, ``psutil.wait_procs`` on its workers can
    raise ``OSError(EINVAL)`` on Linux when ``pidfd_open`` races a reparented
    pid mid-reap (same case as ``electron_dev._wait_gone`` and
    ``ingest_cli_procs._wait_members``).
    """
    for proc in started:
        if proc.poll() is not None:
            continue
        try:
            workers = aa._descendants(psutil.Process(proc.pid))
        except psutil.Error:
            workers = []
        for worker in workers:
            try:
                worker.kill()
            except (psutil.Error, OSError):
                continue
        proc.kill()
        proc.wait(timeout=10)
        try:
            psutil.wait_procs(workers, timeout=aa.STOP_TREE_GRACE_S)
        except OSError as exc:
            if exc.errno != errno.EINVAL:
                raise
            deadline = time.monotonic() + aa.STOP_TREE_GRACE_S
            for worker in workers:
                while time.monotonic() < deadline and _worker_running(worker.pid):
                    time.sleep(0.05)


def _spawn_recorded_queue_tree_for_kill_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, db: Path
) -> tuple[
    subprocess.Popen[str],
    psutil.Process,
    list[subprocess.Popen[str]],
    list[subprocess.Popen[str]],
]:
    """One recorded queue child with a worker grandchild and two bystander children."""
    marker = tmp_path / "worker.pid"
    started = _record_queue_children(monkeypatch, db)
    code = (
        "import os, pathlib, subprocess, sys, time\n"
        f"w = subprocess.Popen([sys.executable, '-c', {_SLEEPER!r}], env=dict(os.environ))\n"
        f"pathlib.Path({str(marker)!r}).write_text(str(w.pid) + '\\n', encoding='utf-8')\n"
        "time.sleep(600)\n"
    )
    env = {**os.environ, "AF_SERVICE_ID": _OWNED_ENV_ID}
    owned = aa.subprocess.Popen([sys.executable, "-c", code, "apps.analysis.queue_cli", str(db)], text=True, env=env)
    bystanders = [
        _own_sleeper(),
        aa.subprocess.Popen(
            [sys.executable, "-c", _SLEEPER, "apps.analysis.queue_cli", str(tmp_path / "other.db")], text=True, env=env
        ),
    ]
    assert started == [owned], "if the recorder misses its own queue child, or takes another, then broken"
    deadline = time.monotonic() + 30
    worker: psutil.Process | None = None
    while time.monotonic() < deadline and worker is None:
        text = marker.read_text(encoding="utf-8") if marker.exists() else ""
        if text.endswith("\n"):
            worker = psutil.Process(int(text))
        else:
            time.sleep(0.05)
    assert worker is not None and worker.ppid() == owned.pid, "the worker must be this test's own grandchild"
    return owned, worker, started, bystanders


def test_stuck_call_cleanup_kills_only_the_recorded_queue_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] cleanup runs [then] the recorded tree dies and another child of pytest lives, [else stop]."""
    db = tmp_path / "state.db"
    owned, worker, started, bystanders = _spawn_recorded_queue_tree_for_kill_test(tmp_path, monkeypatch, db)
    try:
        _kill_recorded_trees(started)
        assert owned.poll() is not None, "if the recorded queue child survives cleanup then broken"
        assert not _worker_running(worker.pid), "if the worker under it survives cleanup then broken"
        time.sleep(0.2)
        alive = [proc.poll() is None for proc in bystanders]
        assert alive == [True, True], f"if cleanup signals a process it did not record then broken: {alive}"
    finally:
        if worker.is_running():
            worker.kill()
        for proc in (owned, *bystanders):
            _reap(proc)


def test_stuck_call_cleanup_survives_wait_procs_einval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] wait_procs raises EINVAL after the queue child is reaped [then] workers still die, [else stop]."""

    def _einval_wait_procs(procs: list[psutil.Process], timeout: float | None = None) -> tuple[list[object], list[object]]:
        raise OSError(errno.EINVAL, "Invalid argument")

    monkeypatch.setattr(psutil, "wait_procs", _einval_wait_procs)
    db = tmp_path / "state.db"
    owned, worker, started, bystanders = _spawn_recorded_queue_tree_for_kill_test(tmp_path, monkeypatch, db)
    try:
        _kill_recorded_trees(started)
        assert owned.poll() is not None, "if the recorded queue child survives cleanup then broken"
        assert not _worker_running(worker.pid), "if the worker under it survives cleanup then broken"
        time.sleep(0.2)
        alive = [proc.poll() is None for proc in bystanders]
        assert alive == [True, True], f"if cleanup signals a process it did not record then broken: {alive}"
    finally:
        if worker.is_running():
            worker.kill()
        for proc in (owned, *bystanders):
            _reap(proc)


def test_a_rising_xrun_abandons_the_in_flight_priority_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] xruns rise during a priority call [then] that call stops, [else stop]."""
    sid = "nextup-a"
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"not-audio")
    db = tmp_path / "state.db"
    conn = state_db.open_rw(db)
    try:
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, duration_ms, file_path, "
            "created_at, updated_at) VALUES (?, 'inferred', 180000, ?, "
            "'2026-10-08T00:00:00Z', '2026-10-08T00:00:00Z')",
            (sid, str(audio)),
        )
    finally:
        conn.close()
    hold = tmp_path / "hold"
    hold.mkdir()
    mirror: dict[str, object] = {"xrun_sentinel": _armed(0)}

    def xruns() -> int | None:
        return aa.mirror_xruns(mirror, age_s=0.0)

    anchor: list[int | None] = [None]
    production = aa.run_lane_via_queue(
        str(db), lambda: sqlite3.connect(db), xruns_fn=xruns, baseline_fn=lambda: anchor[0]
    )
    spec = _HOLD_BACKEND
    queue_children = _record_queue_children(monkeypatch, db)

    def run_lane(lane: str, _backend: str, ids: list[str]) -> dict[str, str]:
        return production(lane, spec, ids)

    world = PlayingWorld([sid])
    src = world.drain()._src
    src.xruns_fn = xruns
    src.run_lane_fn = run_lane
    drain = aa.AheadDrain(src, clock=world.clock, monotonic=world.clock, xrun_anchor=anchor)
    drain.set_next_up([sid])
    outcomes: list[str] = []
    took: list[float] = []

    def _tick() -> None:
        started = time.monotonic()
        outcomes.append(drain.tick())
        took.append(time.monotonic() - started)

    os.environ["AHEAD_XRUN_HOLD_DIR"] = str(hold)
    thread = threading.Thread(target=_tick, name="ahead-xrun-tick")
    thread.start()
    try:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline and not any(hold.iterdir()):
            if not thread.is_alive():
                break
            time.sleep(0.05)
        assert list(hold.iterdir()), (
            "if the priority call never reaches the queue child then broken: "
            f"outcome={outcomes!r} job={drain._status.last_job!r}"
        )
        mirror["xrun_sentinel"] = _armed(1)
        thread.join(30)
        assert not thread.is_alive(), "if a rising xrun waits out the queue timeout then broken"
        elapsed = took[0]
        assert elapsed < 120, f"if the priority call ran toward {aa.QUEUE_TIMEOUT_S:g}s then broken ({elapsed:.1f}s)"
        assert outcomes == [aa.PAUSED_XRUN_STATE]
        assert drain._lane_failed["beatgrid"] == {}
        assert len(queue_children) >= 3, f"if enqueue, run and cancel were not recorded then cleanup is blind: {queue_children}"
        conn = sqlite3.connect(db)
        try:
            open_items = conn.execute(
                "SELECT state FROM analysis_queue_item WHERE state IN ('pending', 'running')"
            ).fetchall()
        finally:
            conn.close()
        assert open_items == [], (
            "if an abandoned batch stays queued or running then broken: " + repr(open_items)
        )
        assert drain.coverage()["while_playing"]["xrun_hold_s"] == aa.XRUN_COOLDOWN_S
        for marker in hold.iterdir():
            assert not _worker_running(int(marker.name)), f"worker {marker.name} still running"
    finally:
        os.environ.pop("AHEAD_XRUN_HOLD_DIR", None)
        if thread.is_alive():
            _kill_recorded_trees(queue_children)
            thread.join(5)


def test_a_rise_since_the_tick_sample_stops_before_a_child(tmp_path: Path) -> None:
    """[if] xruns rose since the tick sample [then] no queue child starts, [else stop]."""
    run = aa.run_lane_via_queue(
        str(tmp_path / "missing.db"),
        lambda: sqlite3.connect(":memory:"),
        xruns_fn=lambda: 2,
        baseline_fn=lambda: 1,
    )
    assert run("beatgrid", "own_beatgrid.backfill", ["s1"]) == {}


def test_terminal_reasons_are_read_without_the_abandon_callback(tmp_path: Path) -> None:
    """[if] a finished item has a reason [then] progress returns it, [else stop]."""
    db = tmp_path / "state.db"
    conn = sqlite3.connect(db)
    try:
        queue_store.ensure_queue_tables(conn)
        now = "2026-10-08T00:00:00Z"
        conn.execute(
            "INSERT INTO analysis_queue_batch "
            "(batch_id, created_at, updated_at, state, workers, band, memory_model, note) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("batch-reasons", now, now, queue_store.BATCH_DONE, 1, "short", "{}", "test"),
        )
        conn.execute(
            "INSERT INTO analysis_queue_item "
            "(batch_id, stable_id, lane, backend, file_path, state, reason, enqueued_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "batch-reasons",
                "s1",
                "beatgrid",
                "own_beatgrid.backfill",
                str(tmp_path / "a.wav"),
                queue_store.ITEM_FAILED,
                "grid_fit_refused",
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    reasons = aa._item_reasons(str(db), "batch-reasons")
    assert reasons.get("s1") == "grid_fit_refused", reasons


# -----------------------------------------------------------------------------
# the xrun guard must PROVE the tree stopped
# -----------------------------------------------------------------------------
# Every process these tests signal is one they spawned. The refusal and
# survivor cases use stand-in objects for the descendants, so no process
# outside this test is ever looked up, signaled or waited on.
_SLEEPER = "import time; time.sleep(600)"
_OWNED_ENV_ID = "com.opendj.tests.ahead-analysis-stop-tree"


def _own_sleeper() -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", _SLEEPER],
        text=True,
        env={**os.environ, "AF_SERVICE_ID": _OWNED_ENV_ID},
    )


def _reap(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=10)


@pytest.mark.parametrize("host_sweep_refused", [False, True], ids=["listed", "host-sweep-refused"])
def test_stop_process_tree_stops_the_child_and_its_own_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host_sweep_refused: bool
) -> None:
    """[if] the queue child has a worker [then] both are dead on return, [else stop].

    host-sweep-refused: psutil's one-sweep listing fails with AccessDenied, as
    one unreadable /proc entry anywhere on the host makes it, and the worker
    must still be found by the per-process walk and killed.
    """
    marker = tmp_path / "worker.pid"
    # The worker inherits AF_SERVICE_ID from the parent this test stamps.
    code = (
        "import os, pathlib, subprocess, sys, time\n"
        f"w = subprocess.Popen([sys.executable, '-c', {_SLEEPER!r}], env=dict(os.environ))\n"
        f"pathlib.Path({str(marker)!r}).write_text(str(w.pid) + '\\n', encoding='utf-8')\n"
        "time.sleep(600)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", code],
        text=True,
        env={**os.environ, "AF_SERVICE_ID": _OWNED_ENV_ID},
    )
    worker: psutil.Process | None = None
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and worker is None:
            text = marker.read_text(encoding="utf-8") if marker.exists() else ""
            if text.endswith("\n"):
                worker = psutil.Process(int(text))
            else:
                time.sleep(0.05)
        assert worker is not None, "if the owned worker never started then this test measured nothing"
        assert worker.ppid() == proc.pid, "the worker must be this test's own grandchild"
        if host_sweep_refused:

            def refused(self: psutil.Process, recursive: bool = False) -> list[psutil.Process]:
                raise psutil.AccessDenied(self.pid)

            monkeypatch.setattr(aa.psutil.Process, "children", refused)
        aa._stop_process_tree(proc)
        monkeypatch.undo()
        assert proc.poll() is not None, "if the queue child outlives the stop then broken"
        assert not _worker_running(worker.pid), "if the analyzer worker outlives the stop then broken"
    finally:
        if worker is not None and worker.is_running():
            worker.kill()
        _reap(proc)


def test_stop_process_tree_raises_when_the_workers_cannot_be_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the descendants cannot be listed [then] the stop raises, [else stop]."""

    class Refusing:
        def __init__(self, pid: int) -> None:
            self.pid = pid

        def suspend(self) -> None:
            return None

        def children(self, recursive: bool = False) -> list[object]:
            raise psutil.AccessDenied(self.pid)

        def create_time(self) -> float:
            raise psutil.AccessDenied(self.pid)  # the per-process fallback cannot read the tree either

    proc = _own_sleeper()
    try:
        monkeypatch.setattr(aa.psutil, "Process", Refusing)
        with pytest.raises(aa.ProcessTreeNotStopped, match="could not suspend and list"):
            aa._stop_process_tree(proc)
        monkeypatch.undo()
        assert proc.poll() is not None, "if a refused listing leaves the queue child running then broken"
    finally:
        monkeypatch.undo()
        _reap(proc)


class _StandInWorker:
    """A descendant that is never a real process: signals to it go nowhere."""

    pid = -1

    def __init__(self, *, refuse: str = "") -> None:
        self._refuse = refuse

    def suspend(self) -> None:
        if self._refuse == "suspend":
            raise psutil.AccessDenied(self.pid)

    def kill(self) -> None:
        if self._refuse == "kill":
            raise psutil.AccessDenied(self.pid)

    def is_running(self) -> bool:
        return True


def _list_stand_in(
    monkeypatch: pytest.MonkeyPatch, worker: _StandInWorker | None, *, survives: bool
) -> None:
    """List ``worker`` under the queue child, or a NEW stand-in per listing when None."""

    class Listing:
        def __init__(self, pid: int) -> None:
            self.pid = pid

        def suspend(self) -> None:
            return None  # the sleeper spawns nothing, so there is nothing to hold still

        def children(self, recursive: bool = False) -> list[_StandInWorker]:
            return [worker if worker is not None else _StandInWorker()]

    def wait_procs(procs: list[_StandInWorker], timeout: float | None = None) -> tuple[list[object], list[object]]:
        return ([], list(procs)) if survives else (list(procs), [])

    monkeypatch.setattr(aa.psutil, "Process", Listing)
    monkeypatch.setattr(aa.psutil, "wait_procs", wait_procs)


def test_stop_process_tree_raises_when_a_worker_survives_the_kill(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a listed worker is still alive after SIGKILL [then] the stop raises, [else stop]."""
    proc = _own_sleeper()
    try:
        _list_stand_in(monkeypatch, _StandInWorker(), survives=True)
        with pytest.raises(aa.ProcessTreeNotStopped, match="still running"):
            aa._stop_process_tree(proc)
        monkeypatch.undo()
        assert proc.poll() is not None
    finally:
        monkeypatch.undo()
        _reap(proc)


@pytest.mark.parametrize("verb", ["suspend", "kill"])
def test_stop_process_tree_raises_when_a_worker_cannot_be_signaled(monkeypatch: pytest.MonkeyPatch, verb: str) -> None:
    """[if] suspending or killing a listed worker is refused [then] the stop raises, [else stop]."""
    proc = _own_sleeper()
    try:
        _list_stand_in(monkeypatch, _StandInWorker(refuse=verb), survives=False)
        with pytest.raises(aa.ProcessTreeNotStopped, match=f"could not {verb}"):
            aa._stop_process_tree(proc)
        monkeypatch.undo()
        assert proc.poll() is not None
    finally:
        monkeypatch.undo()
        _reap(proc)


def test_stop_process_tree_accepts_a_tree_that_stops() -> None:
    """[if] the child and every listed worker stop [then] no error, [else stop]."""
    proc = _own_sleeper()
    try:
        aa._stop_process_tree(proc)
        assert proc.poll() is not None
    finally:
        _reap(proc)


def test_stop_process_tree_raises_when_the_tree_keeps_growing(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] every listing names a new worker [then] the stop raises, [else stop]."""
    proc = _own_sleeper()
    try:
        _list_stand_in(monkeypatch, None, survives=False)
        with pytest.raises(aa.ProcessTreeNotStopped, match="still growing"):
            aa._stop_process_tree(proc)
        monkeypatch.undo()
        assert proc.poll() is not None
    finally:
        monkeypatch.undo()
        _reap(proc)


def _logged_workers(log_path: Path, token: str) -> list[psutil.Process]:
    """The workers this test's own supervisor logged, each checked by its command line."""
    found: list[psutil.Process] = []
    text = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
    for line in text.splitlines():
        try:
            worker = psutil.Process(int(line))
            if token in " ".join(worker.cmdline()):
                found.append(worker)
        except psutil.Error:
            continue  # gone already, which is the state the test asserts
    return found


def test_stop_process_tree_leaves_no_worker_a_live_parent_respawned(tmp_path: Path) -> None:
    """[if] the queue child replaces a dead worker [then] no replacement outlives the stop, [else stop]."""
    log_path = tmp_path / "workers.log"
    token = f"respawn-token-{tmp_path.name}"
    # A pool parent that shuts down slowly: it ignores SIGTERM and starts a
    # replacement each time its worker dies, as a live queue parent can. The
    # worker puts SIGTERM back, because an ignored signal is inherited.
    sleeper = f"import signal, time; signal.signal(signal.SIGTERM, signal.SIG_DFL); time.sleep(600)  # {token}"
    code = (
        "import os, signal, subprocess, sys\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "while True:\n"
        f"    w = subprocess.Popen([sys.executable, '-c', {sleeper!r}], env=dict(os.environ))\n"
        f"    with open({str(log_path)!r}, 'a', encoding='utf-8') as log:\n"
        "        log.write(str(w.pid) + '\\n')\n"
        "    w.wait()\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", code], text=True, env={**os.environ, "AF_SERVICE_ID": _OWNED_ENV_ID}
    )

    def logged() -> list[str]:
        return log_path.read_text(encoding="utf-8").splitlines() if log_path.exists() else []

    def wait_for(count: int) -> None:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and len(logged()) < count:
            time.sleep(0.05)
        assert len(logged()) >= count, f"if the supervisor never logged worker {count} then this test measured nothing"

    try:
        wait_for(1)
        first = psutil.Process(int(logged()[0]))
        assert first.ppid() == proc.pid, "the worker must be this test's own grandchild"
        # Positive control: this parent really does replace a dead worker.
        first.kill()
        wait_for(2)
        aa._stop_process_tree(proc)
        seen = len(logged())
        assert proc.poll() is not None, "if the queue child outlives the stop then broken"
        time.sleep(0.5)
        assert len(logged()) == seen, "if a worker starts after the stop returned then broken"
        alive = [w.pid for w in _logged_workers(log_path, token) if _worker_running(w.pid)]
        assert alive == [], f"if a respawned worker outlives the stop then broken: {alive}"
    finally:
        _reap(proc)
        for worker in _logged_workers(log_path, token):
            try:
                worker.kill()
            except psutil.Error:
                continue


# -----------------------------------------------------------------------------
# closing an abandoned batch: a cleanup failure fails the tick, never a track
# -----------------------------------------------------------------------------
def _abandon_after_enqueue(
    monkeypatch: pytest.MonkeyPatch, replies: Mapping[str, QueueReply | BaseException]
) -> tuple[LaneRun, list[str]]:
    """A lane runner whose xrun counter rises as enqueue returns. ``replies`` maps verb to reply."""
    calls: list[str] = []
    count = [1]

    def queue_cli(args: list[str], db: str, abandon: object = None) -> tuple[int, str, str]:
        calls.append(args[0])
        if args[0] == "enqueue":
            count[0] = 2
            return 0, '{"batch_id": "batch-1"}', ""
        reply = replies[args[0]]
        if isinstance(reply, BaseException):
            raise reply
        return reply

    monkeypatch.setattr(aa, "_queue_cli", queue_cli)
    run = aa.run_lane_via_queue(
        "unused.db", lambda: sqlite3.connect(":memory:"), xruns_fn=lambda: count[0], baseline_fn=lambda: 1
    )
    return run, calls


_TIMEOUT = subprocess.TimeoutExpired(cmd="queue_cli", timeout=aa.QUEUE_TIMEOUT_S)
_CLOSED = (0, '{"items": [{"stable_id": "s1", "state": "cancelled"}]}', "")


def test_an_abandoned_batch_that_closes_fails_no_track(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] cancel and progress prove the batch closed [then] the lane returns no errors, [else stop]."""
    run, calls = _abandon_after_enqueue(monkeypatch, {"cancel": (0, "", ""), "progress": _CLOSED})
    assert run("beatgrid", "own_beatgrid.backfill", ["s1"]) == {}
    assert calls == ["enqueue", "cancel", "progress"], "the analyzer must not start after the rise"


@pytest.mark.parametrize("verb", ["cancel", "progress"])
def test_a_cleanup_timeout_on_the_abandon_path_fails_no_track(monkeypatch: pytest.MonkeyPatch, verb: str) -> None:
    """[if] closing an abandoned batch times out [then] the tick fails and no track does, [else stop]."""
    replies: dict[str, QueueReply | BaseException] = {"cancel": (0, "", ""), "progress": _CLOSED}
    replies[verb] = _TIMEOUT
    run, _calls = _abandon_after_enqueue(monkeypatch, replies)
    with pytest.raises(RuntimeError, match=f"{verb} of abandoned batch batch-1 failed"):
        run("beatgrid", "own_beatgrid.backfill", ["s1"])


def test_a_wedged_analysis_run_still_fails_its_track(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the run itself times out [then] that track fails, [else stop]. Control for the test above."""
    calls: list[str] = []

    def queue_cli(args: list[str], db: str, abandon: object = None) -> tuple[int, str, str]:
        calls.append(args[0])
        if args[0] == "enqueue":
            return 0, '{"batch_id": "batch-1"}', ""
        raise _TIMEOUT

    monkeypatch.setattr(aa, "_queue_cli", queue_cli)
    run = aa.run_lane_via_queue("unused.db", lambda: sqlite3.connect(":memory:"))
    errors = run("beatgrid", "own_beatgrid.backfill", ["s1"])
    assert calls == ["enqueue", "run"] and "timed out" in errors["s1"], errors


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ("{}", "no items list"),
        ('{"items": null}', "no items list"),
        ('{"items": {"s1": "cancelled"}}', "no items list"),
        ("[]", "no items list"),
        ('{"items": [{"stable_id": "s1"}]}', "item with no state"),
        ('{"items": ["cancelled"]}', "item with no state"),
        ("not json", "not JSON"),
    ],
)
def test_a_progress_reply_without_items_never_reads_as_a_closed_batch(
    monkeypatch: pytest.MonkeyPatch, body: str, why: str
) -> None:
    """[if] progress after cancel has no usable items [then] the cancel raises, [else stop]."""
    run, _calls = _abandon_after_enqueue(monkeypatch, {"cancel": (0, "", ""), "progress": (0, body, "")})
    with pytest.raises(RuntimeError, match=why):
        run("beatgrid", "own_beatgrid.backfill", ["s1"])


def test_an_abandoned_batch_still_open_after_cancel_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] an item is still running after cancel [then] the cancel raises, [else stop]."""
    still = (0, '{"items": [{"stable_id": "s1", "state": "running"}]}', "")
    run, _calls = _abandon_after_enqueue(monkeypatch, {"cancel": (0, "", ""), "progress": still})
    with pytest.raises(RuntimeError, match="not proven closed after cancel"):
        run("beatgrid", "own_beatgrid.backfill", ["s1"])


# Read from the queue's own state list, not from the code under test.
_QUEUE_CLOSED_STATES = sorted(set(queue_store.ITEM_STATES) - {queue_store.ITEM_PENDING, queue_store.ITEM_RUNNING})


def _items(*pairs: tuple[str, str]) -> tuple[int, str, str]:
    return 0, json.dumps({"items": [{"stable_id": sid, "state": state} for sid, state in pairs]}), ""


@pytest.mark.parametrize(
    ("reply", "why"),
    [
        (_items(), "expected exactly"),  # an empty list where two items are expected
        (_items(("s1", "cancelled")), "expected exactly"),  # s2 is missing
        (_items(("s1", "cancelled"), ("s2", "cancelled"), ("s3", "running")), "expected exactly"),  # an extra
        (_items(("s1", "cancelled"), ("s1", "cancelled")), "expected exactly"),  # s1 twice, no s2
        (_items(("s1", "cancelled"), ("s2", "paused")), "not proven closed"),  # a state the queue does not have
        (_items(("s1", "cancelled"), ("s2", "pending")), "not proven closed"),
        ((0, '{"items": [{"state": "cancelled"}, {"stable_id": "s2", "state": "cancelled"}]}', ""), "no stable_id"),
    ],
)
def test_only_every_enqueued_track_in_a_closed_state_proves_the_batch_closed(
    monkeypatch: pytest.MonkeyPatch, reply: tuple[int, str, str], why: str
) -> None:
    """[if] progress omits a track or names a state that is not closed [then] the cancel raises, [else stop]."""
    run, _calls = _abandon_after_enqueue(monkeypatch, {"cancel": (0, "", ""), "progress": reply})
    with pytest.raises(RuntimeError, match=why):
        run("beatgrid", "own_beatgrid.backfill", ["s1", "s2"])


def test_every_closed_state_the_queue_has_is_accepted_and_no_other() -> None:
    """[if] the closed set drifts from the queue's own states [then] broken, [else stop]."""
    assert set(_QUEUE_CLOSED_STATES) == aa.CLOSED_ITEM_STATES
    assert {queue_store.ITEM_PENDING, queue_store.ITEM_RUNNING}.isdisjoint(aa.CLOSED_ITEM_STATES)


@pytest.mark.parametrize("state", _QUEUE_CLOSED_STATES)
def test_a_batch_whose_tracks_are_all_closed_fails_no_track(monkeypatch: pytest.MonkeyPatch, state: str) -> None:
    """[if] every enqueued track is listed in a closed state [then] no error, [else stop]. Overshoot control."""
    reply = _items(("s2", state), ("s1", "cancelled"))
    run, calls = _abandon_after_enqueue(monkeypatch, {"cancel": (0, "", ""), "progress": reply})
    assert run("beatgrid", "own_beatgrid.backfill", ["s1", "s2"]) == {}
    assert calls == ["enqueue", "cancel", "progress"]


def test_an_unreadable_counter_mid_call_closes_the_batch_and_fails_the_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the counter turns malformed after enqueue [then] the batch is cancelled and the tick fails, [else stop]."""
    calls: list[str] = []
    mirror: dict[str, object] = {"xrun_sentinel": _armed(1)}

    def queue_cli(args: list[str], db: str, abandon: object = None) -> tuple[int, str, str]:
        calls.append(args[0])
        if args[0] == "enqueue":
            mirror["xrun_sentinel"] = {"xruns": True}
            return 0, '{"batch_id": "batch-1"}', ""
        return {"cancel": (0, "", ""), "progress": _CLOSED}[args[0]]

    monkeypatch.setattr(aa, "_queue_cli", queue_cli)
    run = aa.run_lane_via_queue(
        "unused.db",
        lambda: sqlite3.connect(":memory:"),
        xruns_fn=lambda: aa.mirror_xruns(mirror, age_s=0.0),
        baseline_fn=lambda: 1,
    )
    with pytest.raises(aa.MirrorContractError):
        run("beatgrid", "own_beatgrid.backfill", ["s1"])
    assert calls == ["enqueue", "cancel", "progress"]


# -----------------------------------------------------------------------------
# the xrun guard is for while-playing runs only: the idle drain is never abandoned
# -----------------------------------------------------------------------------
class _WiredDrain:
    """A drain and the production lane runner wired as ``build_for_app`` wires them.

    The queue CLI is replaced by a recorder. The xrun counter rises when the
    verb in ``rise_on`` is called, which is a rise in the middle of the batch.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, playing: bool, rise_on: str) -> None:
        self.calls: list[tuple[str, bool, int | None]] = []
        self.count: int | None = 5
        self.anchor: list[int | None] = [None]
        self.ids: list[str] = []
        self.cancelled = False
        self.world = PlayingWorld(["a", "b"])
        self.world.playing = playing

        def queue_cli(args: list[str], db: str, abandon: object = None) -> tuple[int, str, str]:
            # verb, whether an abandon hook came with it, the baseline the runner could read
            self.calls.append((args[0], abandon is not None, self.anchor[0]))
            if args[0] == rise_on and self.count is not None:
                self.count += 1
            if args[0] == "run" and callable(abandon) and abandon():
                raise aa.LaneAbandoned()
            ids = [args[i + 1] for i, arg in enumerate(args) if arg == "--stable-id"] or self.ids
            self.ids = ids
            closed = [{"stable_id": sid, "state": "cancelled" if args[0] == "progress" and self.cancelled else "done"} for sid in ids]
            self.cancelled = self.cancelled or args[0] == "cancel"
            return 0, json.dumps({"batch_id": "batch-1", "items": closed}), ""

        monkeypatch.setattr(aa, "_queue_cli", queue_cli)
        monkeypatch.setattr(aa, "done_ids", lambda _conn_factory, _backend: set(self.world.present))
        src = self.world.drain()._src
        src.xruns_fn = lambda: self.count
        src.run_lane_fn = aa.run_lane_via_queue(
            "unused.db", lambda: sqlite3.connect(":memory:"), xruns_fn=src.xruns_fn, baseline_fn=lambda: self.anchor[0]
        )
        self.drain = aa.AheadDrain(src, clock=self.world.clock, monotonic=self.world.clock, xrun_anchor=self.anchor)

    @property
    def verbs(self) -> list[str]:
        return [verb for verb, _hooked, _baseline in self.calls]


def test_an_xrun_rise_during_an_idle_batch_does_not_abandon_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] xruns rise while the idle drain runs a batch [then] the batch completes, [else stop]."""
    wired = _WiredDrain(monkeypatch, playing=False, rise_on="run")
    outcome = wired.drain.tick()
    assert outcome.startswith("ran:"), outcome
    assert wired.count == 6, "if the counter never rose mid-batch then this test measured nothing"
    assert wired.verbs == ["enqueue", "run", "progress"], f"if an idle batch is cancelled on an xrun then broken: {wired.verbs}"
    hooked = [(verb, baseline) for verb, hook, baseline in wired.calls if hook or baseline is not None]
    assert hooked == [], f"if an idle queue call carries an abandon hook or a baseline then broken: {hooked}"
    assert all(failed == {} for failed in wired.drain._lane_failed.values())


def test_an_xrun_rise_during_a_while_playing_run_still_abandons_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] xruns rise during a next-up run [then] it is abandoned and its batch cancelled, [else stop]."""
    wired = _WiredDrain(monkeypatch, playing=True, rise_on="run")
    wired.drain.set_next_up(["b"])
    outcome = wired.drain.tick()
    assert wired.count == 6, "if the counter never rose mid-run then this test measured nothing"
    assert wired.verbs == ["enqueue", "run", "cancel", "progress"], f"if a rise leaves the run going then broken: {wired.verbs}"
    assert ("run", True, 5) in wired.calls, f"the run must carry the hook and the tick sample: {wired.calls}"
    assert outcome == aa.PAUSED_XRUN_STATE
    assert wired.drain._lane_failed["beatgrid"] == {}, "an abandoned track must stay eligible"
    assert wired.anchor == [None], "if the baseline outlives the while-playing run then the next idle batch is armed"


def test_an_idle_batch_after_a_while_playing_run_is_not_armed(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] playback stops after a next-up run [then] the next idle batch has no baseline, [else stop]."""
    wired = _WiredDrain(monkeypatch, playing=True, rise_on="never")
    wired.drain.set_next_up(["b"])
    assert wired.drain.tick() == "priority:beatgrid"
    wired.world.playing = False
    wired.calls.clear()
    assert wired.drain.tick().startswith("ran:")
    assert [(hook, baseline) for _verb, hook, baseline in wired.calls] == [(False, None)] * 3, wired.calls


@pytest.mark.parametrize(
    "sentinel", [{"xruns": True}, {"xruns": 0, "detector": "a-state-this-engine-does-not-know"}, "armed"]
)
def test_a_malformed_xrun_counter_fails_the_idle_tick_too(sentinel: object) -> None:
    """[if] the counter is malformed and no deck plays [then] the tick raises and runs nothing, [else stop].

    The idle drain never consults the guard, but swallowing the contract error
    while idle would hide wire drift until a deck happened to play.
    """
    world = PlayingWorld(["a", "b"])
    world.playing = False
    drain = world.drain()
    drain._src.xruns_fn = lambda: aa.mirror_xruns({"xrun_sentinel": sentinel}, age_s=0.0)
    with pytest.raises(aa.MirrorContractError, match="xrun_sentinel"):
        drain.tick()
    assert world.lane_runs == [], "if a malformed counter lets idle work run then broken"


def test_control_an_absent_xrun_counter_does_not_stop_the_idle_drain() -> None:
    """[if] no deck plays and the page publishes no counter [then] idle work still runs, [else stop].

    The overshoot of the test above is "any missing counter blocks the drain".
    """
    world = PlayingWorld(["a", "b"])
    world.playing = False
    drain = world.drain()
    drain._src.xruns_fn = lambda: aa.mirror_xruns({}, age_s=0.0)
    assert drain.tick().startswith("ran:")
    assert world.lane_runs != []


# -----------------------------------------------------------------------------
# beside the timeout set-aside (NATIVE-33) and the quit halt (INSTALL-36)
# -----------------------------------------------------------------------------
_LANE_TIMEOUT = f"{aa.TIMEOUT_REASON} after {aa.QUEUE_TIMEOUT_S:g} s"


class _SlowBeatgridWorld(PlayingWorld):
    """A playing world whose beatgrid runs time out while ``slow`` is set."""

    slow = True

    def run_lane(self, lane: str, _backend: str, ids: list[str]) -> dict[str, str]:
        if lane == "beatgrid" and self.slow:
            self.lane_runs.append((lane, list(ids)))
            return dict.fromkeys(ids, _LANE_TIMEOUT)
        return super().run_lane(lane, _backend, ids)


def _world_with_a_set_aside_beatgrid_batch() -> tuple[_SlowBeatgridWorld, aa.AheadDrain]:
    """An idle drain whose first beatgrid batch timed out, so both tracks are set aside."""
    world = _SlowBeatgridWorld(["a", "b"])
    world.playing = False
    drain = world.drain()
    for _ in range(10):
        if drain._lane_set_aside["beatgrid"]:
            break
        drain.tick()
    assert drain._lane_set_aside["beatgrid"] == ["a", "b"], "the control: the idle timeout set the batch aside"
    world.playing = True
    drain.set_next_up(["b"])
    return world, drain


def test_a_next_up_track_set_aside_by_an_idle_timeout_still_gets_its_grid_while_playing() -> None:
    """[if] the next-up track sits in a set-aside batch [then] it is still gridded alone while playing, [else stop]."""
    world, drain = _world_with_a_set_aside_beatgrid_batch()
    world.slow = False
    before = len(world.lane_runs)
    assert drain.tick() == "priority:beatgrid"
    assert world.lane_runs[before:] == [("beatgrid", ["b"])]
    world.playing = False
    for _ in range(12):
        if drain.tick() == "green":
            break
    assert world.lane_runs.count(("beatgrid", ["b"])) == 1, f"if a gridded track is retried alone again then broken: {world.lane_runs}"
    assert drain._lane_set_aside["beatgrid"] == []


def test_a_while_playing_timeout_is_the_one_retry_alone_of_a_set_aside_track() -> None:
    """[if] a set-aside track times out alone while playing [then] the idle drain does not retry it again, [else stop]."""
    world, drain = _world_with_a_set_aside_beatgrid_batch()
    assert drain.tick() == "priority:beatgrid"
    assert drain._lane_failed["beatgrid"] == {"b": _LANE_TIMEOUT}
    assert drain._lane_set_aside["beatgrid"] == ["a"], "if the failed track is still set aside then it is tried a third time"
    world.playing = False
    for _ in range(12):
        if drain.tick() == "green":
            break
    assert world.lane_runs.count(("beatgrid", ["b"])) == 1, f"if a set-aside track is tried more than once more then broken: {world.lane_runs}"
    assert world.lane_runs.count(("beatgrid", ["a"])) == 1, "the control: the other set-aside track still gets its one retry"


@pytest.mark.parametrize("counter_after", [6, None])
def test_an_abandoned_while_playing_run_is_neither_a_lane_timeout_nor_a_set_aside(
    monkeypatch: pytest.MonkeyPatch, counter_after: int | None
) -> None:
    """[if] a next-up run is abandoned for an xrun or a missing counter [then] no timeout is recorded, [else stop]."""
    wired = _WiredDrain(monkeypatch, playing=True, rise_on="never")
    recorder = aa._queue_cli

    def queue_cli(args: list[str], db: str, abandon: Callable[[], bool] | None = None) -> QueueReply:
        if args[0] == "run":
            wired.count = counter_after
        return recorder(args, db, abandon)

    monkeypatch.setattr(aa, "_queue_cli", queue_cli)
    wired.drain.set_next_up(["b"])
    wired.drain.tick()
    assert wired.verbs == ["enqueue", "run", "cancel", "progress"], f"the control: the run was abandoned: {wired.verbs}"
    assert all(held == [] for held in wired.drain._lane_set_aside.values()), wired.drain._lane_set_aside
    assert all(failed == {} for failed in wired.drain._lane_failed.values()), (
        f"if an abandoned run is recorded against its track then broken: {wired.drain._lane_failed}"
    )
    assert wired.drain.status().unavailable == {}


@pytest.mark.requirement("INSTALL-36")
def test_a_halted_drain_starts_no_while_playing_run() -> None:
    """[if] the drain is halted [then] a while-playing tick forks no queue CLI, [else stop]."""
    world = PlayingWorld(["a", "b"])
    drain = world.drain()
    drain.set_next_up(["a", "b"])
    assert drain.tick() == "priority:beatgrid", "the control: unhalted, this tick runs a next-up track"
    drain.halt()
    runs = len(world.lane_runs)
    drain.tick()
    assert len(world.lane_runs) == runs, "if a halted drain still starts a while-playing run then broken"


@pytest.mark.requirement("INSTALL-36")
def test_a_quit_while_held_for_a_missing_xrun_counter_stops_inside_the_join_bound() -> None:
    """[if] the quit lands while the drain holds for a missing counter [then] the loop ends inside STOP_JOIN_S, [else stop]."""
    world = PlayingWorld(["a"])
    world.xruns = None
    drain = world.drain()
    drain._grace_over = True
    drain.set_next_up(["a"])
    drain.start()
    thread = drain._thread
    assert thread is not None
    deadline = time.monotonic() + 10.0
    while drain.status().state != aa.PAUSED_NO_XRUN_COUNTER_STATE and time.monotonic() < deadline:
        time.sleep(0.02)
    assert drain.status().state == aa.PAUSED_NO_XRUN_COUNTER_STATE, "the control: the loop reached the hold"
    began = time.monotonic()
    drain.stop()
    took = time.monotonic() - began
    assert not thread.is_alive(), "if the loop outlives stop() then broken"
    assert took < aa.STOP_JOIN_S, f"if the quit waits out the paused interval then broken: {took:.2f} s"
    assert took < aa.PAUSED_INTERVAL_S / 2, f"the halt must wake the loop, not wait for its timer: {took:.2f} s"
    assert world.lane_runs == []


_DURATION_REFUSAL = "duration_unknown: no positive duration is known for this track"
_KEY_GUESS_REFUSAL = "no_tonal_center: ambiguous_margin"
_R2_MISSING = "MissingEnvError: Missing required env vars: R2_ACCOUNT_ID"


def _world_after_xrun_hold_with_next_up(sid: str) -> tuple[PlayingWorld, aa.AheadDrain]:
    world = PlayingWorld(["a", sid])
    drain = world.drain()
    assert drain.tick() == "paused_playing"
    world.xruns = 1
    drain.set_next_up([sid])
    assert drain.tick() == aa.PAUSED_XRUN_STATE
    world.clock.now += aa.XRUN_COOLDOWN_S
    world.lane_runs.clear()
    return world, drain


def test_after_xrun_hold_a_duration_refused_beatgrid_still_runs_for_next_up() -> None:
    """[if] next-up lacks a grid and beatgrid was duration_refused [then] beatgrid runs that tick, [else stop]."""
    world, drain = _world_after_xrun_hold_with_next_up("t7")
    drain._lane_failed["beatgrid"]["t7"] = _DURATION_REFUSAL
    assert drain.tick() == "priority:beatgrid"
    assert world.lane_runs == [("beatgrid", ["t7"])]


def test_a_key_guess_refusal_does_not_skip_next_up_beatgrid() -> None:
    """[if] key-guess was refused but beatgrid is still missing [then] beatgrid runs, [else stop]."""
    world, drain = _world_after_xrun_hold_with_next_up("t7")
    drain._lane_failed["key"]["t7"] = _KEY_GUESS_REFUSAL
    assert drain.tick() == "priority:beatgrid"
    assert world.lane_runs == [("beatgrid", ["t7"])]


def test_tag_refusal_does_not_run_while_a_deck_plays_and_beatgrid_is_still_due() -> None:
    """[if] next-up is tag-blank while a deck plays [then] beatgrid runs not tags, [else stop]."""
    world, drain = _world_after_xrun_hold_with_next_up("t7")
    world.blank = {"t7"}
    drain._tags_failed["t7"] = "the file still reads no tags or no duration"
    assert drain.tick() == "priority:beatgrid"
    assert world.tag_runs == []
    assert world.lane_runs == [("beatgrid", ["t7"])]


def test_a_flat_xrun_counter_after_the_hold_does_not_stay_in_paused_xrun() -> None:
    """[if] the xrun counter is flat after XRUN_COOLDOWN_S [then] beatgrid runs not paused_xrun, [else stop]."""
    world, drain = _world_after_xrun_hold_with_next_up("b")
    world.xruns = 1
    assert drain.tick() == "priority:beatgrid"
    assert drain.tick() not in {aa.PAUSED_XRUN_STATE, "paused_playing"}


def test_missing_r2_env_marks_beatgrid_unavailable_without_a_while_playing_run() -> None:
    """[if] cloud-offload logs MissingEnvError for R2 [then] beatgrid is unavailable while playing, [else stop]."""
    world, drain = _world_after_xrun_hold_with_next_up("t7")
    drain._status.unavailable["beatgrid"] = _R2_MISSING
    assert drain.tick() == "paused_playing"
    assert world.lane_runs == []
    assert drain.status().unavailable["beatgrid"] == _R2_MISSING


# -----------------------------------------------------------------------------
# the queue CLI prints its refusal on stdout and its log lines on stderr
# -----------------------------------------------------------------------------
_POOL_LOG = "analysis pool startup: chose 4 worker(s): min(4 by duration band) (batch b1, planned 4)\n"
_REFUSAL = "[ERROR] no Beat This! checkpoint is provisioned on this host\n"


@pytest.mark.parametrize(
    ("out", "err", "expected", "absent"),
    [
        (_REFUSAL, _POOL_LOG, "no Beat This! checkpoint is provisioned", "pool startup"),
        (_REFUSAL, "", "no Beat This! checkpoint is provisioned", "pool startup"),
        # the overshoot controls: stderr still names the reason when stdout has no refusal
        ('{"batch_id": "b1"}\n', _POOL_LOG + "ValueError: boom\n", "ValueError: boom", "batch_id"),
        (_REFUSAL, _POOL_LOG + "[ERROR] the lease is held\n", "the lease is held", "checkpoint"),
    ],
    ids=["refusal-beside-log-lines", "refusal-alone", "stderr-exception", "stderr-refusal"],
)
def test_a_failed_run_is_named_by_the_refusal_not_by_a_log_line(
    monkeypatch: pytest.MonkeyPatch, out: str, err: str, expected: str, absent: str
) -> None:
    """[if] a run's refusal is on stdout and stderr holds log lines [then] the refusal is the reason, [else stop]."""
    def queue_cli(args: list[str], db: str, abandon: object = None) -> tuple[int, str, str]:
        if args[0] == "enqueue":
            return 0, '{"batch_id": "b1"}', ""
        if args[0] == "run":
            return 2, out, err
        return 0, '{"items": [{"stable_id": "s1", "state": "pending"}]}', ""

    monkeypatch.setattr(aa, "_queue_cli", queue_cli)
    monkeypatch.setattr(aa, "done_ids", lambda _conn_factory, _backend: set())
    run = aa.run_lane_via_queue("unused.db", lambda: sqlite3.connect(":memory:"))
    reason = run("beatgrid", "own_beatgrid.backfill", ["s1"])["s1"]
    assert expected in reason, f"if a log line replaces the reason the CLI gave then broken: {reason}"
    assert absent not in reason, reason


@pytest.mark.parametrize("ending", ["reaped", "zombie"])
def test_a_worker_that_exits_between_listing_and_kill_counts_as_stopped(
    monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    """[if] a listed worker exits before the kill reaches it [then] the stop succeeds, [else stop].

    Deterministic: the listing names a real process, and the test ends it
    after the suspend and before the kill, either reaped (the pid is gone, so
    the kill raises NoSuchProcess) or left a zombie. The control is a process
    nothing listed: it is never signaled and is still running afterwards.
    """
    sleeper = [sys.executable, "-c", "import time; time.sleep(60)"]
    queue_child = subprocess.Popen(sleeper, text=True)
    doomed = subprocess.Popen(sleeper)
    unrelated = subprocess.Popen(sleeper)
    try:
        listed = psutil.Process(doomed.pid)
        listings = iter([[listed]])
        monkeypatch.setattr(aa, "_descendants", lambda _root: next(listings, [listed]))
        signal_workers = aa._signal_workers
        seen: list[str] = []

        def end_it_before_the_kill(workers, verb, problems):  # type: ignore[no-untyped-def]
            seen.append(verb)
            if verb == "kill":
                doomed.kill()
                if ending == "reaped":
                    doomed.wait(timeout=10)
                else:
                    deadline = time.monotonic() + 10
                    while listed.status() != psutil.STATUS_ZOMBIE:
                        assert time.monotonic() < deadline, "control: the worker never became a zombie"
                        time.sleep(0.01)
            signal_workers(workers, verb, problems)

        monkeypatch.setattr(aa, "_signal_workers", end_it_before_the_kill)
        aa._stop_process_tree(queue_child)
        assert seen == ["suspend", "kill"], "control: the worker was listed, suspended, then killed"
        assert queue_child.poll() is not None, "the queue child itself was stopped"
        assert not _worker_running(doomed.pid)
        assert unrelated.poll() is None, "control: a process nobody listed is never signaled"
        assert psutil.Process(unrelated.pid).status() != psutil.STATUS_STOPPED
    finally:
        for proc in (queue_child, doomed, unrelated):
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)


@pytest.mark.parametrize("vanishes", [True, False])
def test_the_running_probe_reads_a_pid_reaped_mid_read_as_not_running(
    monkeypatch: pytest.MonkeyPatch, vanishes: bool
) -> None:
    """[if] the pid is reaped between the handle and the status read [then] it reads not running, [else stop].

    The race job 124401983656 hit, made deterministic: the handle builds,
    then the status read finds the process gone. The control is a process
    that is still there, which still reads running.
    """

    class Handle:
        def __init__(self, pid: int) -> None:
            self.pid = pid

        def is_running(self) -> bool:
            return True

        def status(self) -> str:
            if vanishes:
                raise psutil.NoSuchProcess(self.pid)
            return psutil.STATUS_SLEEPING

    monkeypatch.setattr(psutil, "Process", Handle)
    assert _worker_running(4242) is (not vanishes)


def test_a_page_that_counts_hold_xruns_is_guarded_by_them() -> None:
    """[if] the sentinel carries hold_xruns [then] that count guards analysis, not every xrun, [else stop].

    XRUNHOLD-01: 6 ms gaps read off a 1 ms clock against 5.5 ms are rounding,
    so the page does not count them toward the hold; an older page without
    the field is still guarded by every xrun.
    """
    sentinel = {"xruns": 40, "hold_xruns": 2, "detector": aa.XRUN_DETECTOR_ARMED}
    assert aa.mirror_xruns({"xrun_sentinel": sentinel}, age_s=0.0) == 2, "if rounding xruns hold analysis then broken"
    assert aa.mirror_xruns({"xrun_sentinel": _armed(40)}, age_s=0.0) == 40
    bad = {"xruns": 40, "hold_xruns": -1, "detector": aa.XRUN_DETECTOR_ARMED}
    with pytest.raises(aa.MirrorContractError):
        aa.mirror_xruns({"xrun_sentinel": bad}, age_s=0.0)


@pytest.mark.requirement("ANALYSIS-15050")
def test_queue_run_stdout_relays_analysis_changed_to_the_engine_hub(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] queue run JSON names a commit [then] the engine hub gets analysis.changed, [else stop]."""

    class Hub:
        def __init__(self) -> None:
            self.published: list[tuple[str, dict[str, object]]] = []

        def publish(self, topic: str, payload: dict[str, object]) -> None:
            self.published.append((topic, payload))

    hub = Hub()
    shared_events.set_hub(hub)
    track = "deck-track"

    def queue_cli(args: list[str], db: str, abandon: object = None) -> QueueReply:
        verb = args[0]
        if verb == "enqueue":
            return 0, json.dumps({"batch_id": "batch-playing"}), ""
        if verb == "run":
            payload = {"committed": [{"stable_id": track, "lane": "beatgrid"}]}
            return 0, json.dumps(payload), ""
        if verb == "progress":
            items = [{"stable_id": track, "state": "done", "reason": None}]
            return 0, json.dumps({"items": items}), ""
        raise AssertionError(f"unexpected queue verb {verb}")

    monkeypatch.setattr(aa, "_queue_cli", queue_cli)
    monkeypatch.setattr(aa, "done_ids", lambda _conn_factory, _backend: {track})
    run = aa.run_lane_via_queue("unused.db", lambda: sqlite3.connect(":memory:"))
    errors = run("beatgrid", "own_beatgrid.backfill", [track])
    shared_events.set_hub(None)
    assert errors == {}
    assert hub.published == [
        ("analysis.changed", {"stable_id": track, "lane": "beatgrid"}),
    ]
