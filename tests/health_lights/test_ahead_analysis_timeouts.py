"""A lane call that times out never holds the rest of the import (NATIVE-33).

Measured on a clean install, Thu 8 Oct 2026: 15 tracks imported from a folder,
no rekordbox. The first beatgrid batch (4 tracks) hit the 900 s queue timeout,
and the drain re-ran those 4 one at a time with 900 s each before anything
else. 25 minutes in, loudness and waveform stood at 4 of 15 and nothing had
been queued for the other 11.

Regression lines:
  - if a timed-out batch is re-run before the other tracks' lanes then broken
  - if the lane that timed out gets the queue back while a lane that did not is waiting then broken
  - if a set-aside track is never tried again then broken
  - if a set-aside track is tried more than once more then broken
  - if a timeout closes the lane for every other track then broken
  - if key runs for a set-aside track before its beatgrid retry then broken
  - if a batch that failed some other shared way is no longer re-run one by one then broken

[if] a timed-out lane call delays any other track's lanes [then] fail, [else stop].
"""
from __future__ import annotations

import sqlite3
import subprocess

import pytest

from apps.webui.server import ahead_analysis as aa
from tests.health_lights.test_ahead_analysis import World, _run_to_green

pytestmark = pytest.mark.requirement("NATIVE-33")

TIMEOUT = f"queue call timed out after {aa.QUEUE_TIMEOUT_S:g} s"
TRACKS = [f"t{i:02d}" for i in range(15)]
FIRST = TRACKS[: aa.LANE_CHUNK]
REST = TRACKS[aa.LANE_CHUNK :]


def _world(slow: set[str], lane: str = "beatgrid") -> World:
    """A folder-only library where any ``lane`` run holding a ``slow`` track times out.

    The production runner fails every id of a timed-out call with one reason
    (``run_lane_via_queue``), so the whole batch reads the same here.
    """
    world = World(list(TRACKS))
    world.strips = set(world.present)

    def run_lane(name: str, _backend: str, ids: list[str]) -> dict[str, str]:
        world.lane_runs.append((name, list(ids)))
        if name == lane and slow & set(ids):
            return dict.fromkeys(ids, TIMEOUT)
        world.done[name].update(ids)
        return {}

    world.run_lane = run_lane  # type: ignore[method-assign]
    return world


def _tick_to_first_beatgrid(world: World, drain: aa.AheadDrain) -> int:
    """Tick until a beatgrid batch has run; the index of that run."""
    for _ in range(50):
        lanes = [lane for lane, _ids in world.lane_runs]
        if "beatgrid" in lanes:
            return lanes.index("beatgrid")
        drain.tick()
    raise AssertionError(f"beatgrid never ran: {world.lane_runs}")



def test_a_timed_out_batch_does_not_hold_the_other_tracks() -> None:
    """[if] a beatgrid batch times out [then] the next run is another track's lane, [else stop]."""
    world = _world(set(FIRST))
    drain = world.drain()
    at = _tick_to_first_beatgrid(world, drain)
    assert world.lane_runs[at] == ("beatgrid", FIRST), "the control: the first beatgrid batch is the one that times out"
    drain.tick()
    assert world.lane_runs[at + 1] == ("loudness", REST[: aa.LANE_CHUNK]), (
        "if a timed-out batch is re-run before the other tracks' lanes then broken"
    )


def test_the_lanes_that_did_not_time_out_finish_for_every_track_first() -> None:
    """[if] beatgrid timed out once [then] loudness and waveform cover the library before it runs again."""
    world = _world(set(FIRST))
    drain = world.drain()
    at = _tick_to_first_beatgrid(world, drain)
    for _ in range(50):
        if any(lane in ("beatgrid", "key") for lane, _ids in world.lane_runs[at + 1 :]):
            break
        assert drain.tick() != "green", "if the drain goes green with beatgrid never tried again then broken"
    back = next(i for i, (lane, _ids) in enumerate(world.lane_runs) if i > at and lane in ("beatgrid", "key"))
    cheap_done = {lane: {sid for name, ids in world.lane_runs[:back] if name == lane for sid in ids}
                  for lane in ("loudness", "waveform")}
    for cheap, done in cheap_done.items():
        assert done == set(TRACKS), (
            f"if {cheap} still lacks tracks when the lane that timed out gets the queue back then broken"
        )
    assert world.lane_runs[back] == ("beatgrid", REST[: aa.LANE_CHUNK]), (
        "if the tracks that never timed out do not get beatgrid before the set-aside ones then broken"
    )


def test_set_aside_tracks_are_retried_alone_once_and_fail_by_name() -> None:
    """[if] only one track is slow [then] its three batch mates finish alone and it fails by name."""
    slow = FIRST[1]
    world = _world({slow})
    drain = world.drain()
    _run_to_green(drain)
    beatgrid_runs = [ids for lane, ids in world.lane_runs if lane == "beatgrid"]
    solo = [ids for ids in beatgrid_runs if len(ids) == 1]
    assert solo == [[sid] for sid in FIRST], "if a set-aside track is not retried alone exactly once then broken"
    assert beatgrid_runs.index([FIRST[0]]) > beatgrid_runs.index(REST[-3:]), (
        "if a set-aside track is retried before the rest of the library has beatgrid then broken"
    )
    cov = drain.refresh_coverage()["lanes"]["beatgrid"]
    assert cov["unavailable"] is None, "if a timeout closes the lane for every other track then broken"
    assert cov["failed"] == 1 and cov["failed_reasons"] == {TIMEOUT: 1}
    assert cov["done"] == len(TRACKS) - 1 and cov["missing"] == 0
    assert world.done["key"] == set(TRACKS), "if a terminal beatgrid timeout strands key then broken"


def test_key_waits_for_the_beatgrid_retry_of_a_set_aside_track() -> None:
    """[if] a track's beatgrid is set aside [then] key does not run for it until the retry ended."""
    world = _world({FIRST[0]})
    drain = world.drain()
    _run_to_green(drain)
    for sid in FIRST:
        retry = world.lane_runs.index(("beatgrid", [sid]))
        key_run = next(i for i, (lane, ids) in enumerate(world.lane_runs) if lane == "key" and sid in ids)
        assert key_run > retry, f"if key runs for {sid} before its beatgrid retry then broken"


def test_a_host_that_times_out_every_batch_still_ends_and_keeps_the_lane_open() -> None:
    """[if] every beatgrid run times out [then] each track fails once by name and the drain goes green."""
    world = _world(set(TRACKS))
    drain = world.drain()
    _run_to_green(drain)
    beatgrid_runs = [ids for lane, ids in world.lane_runs if lane == "beatgrid"]
    assert sorted(sid for ids in beatgrid_runs if len(ids) == 1 for sid in ids) == TRACKS, (
        "if a set-aside track is retried alone more or less than once then broken"
    )
    cov = drain.refresh_coverage()["lanes"]
    assert cov["beatgrid"]["failed"] == len(TRACKS) and cov["beatgrid"]["unavailable"] is None
    assert cov["loudness"]["done"] == cov["waveform"]["done"] == len(TRACKS)


def test_retry_failed_forgets_the_set_aside_tracks() -> None:
    """[if] the user asks for a retry [then] a set-aside batch is a normal batch again."""
    slow = set(FIRST)
    world = _world(slow)
    drain = world.drain()
    at = _tick_to_first_beatgrid(world, drain)
    assert world.lane_runs[at] == ("beatgrid", FIRST)
    slow.clear()
    drain.retry_failed()
    drain.tick()
    assert world.lane_runs[-1] == ("beatgrid", FIRST), "if a retry leaves the batch set aside then broken"


def test_another_shared_failure_is_still_rerun_one_by_one_at_once() -> None:
    """The overshoot control: only a timeout is set aside, any other shared reason reruns now."""
    world = World(list(TRACKS))
    world.strips = set(world.present)
    world.lane_error = "queue run exit 5: one record broke its contract"
    drain = world.drain()
    drain.tick()
    assert world.lane_runs == [("loudness", FIRST)] + [("loudness", [sid]) for sid in FIRST]


def test_the_real_runner_words_a_timeout_the_way_the_drain_reads_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the runner's timeout reason stops matching ``TIMEOUT_REASON`` [then] nothing is set aside."""
    def boom(args: list[str], db: str) -> tuple[int, str, str]:
        raise subprocess.TimeoutExpired(cmd="queue_cli", timeout=aa.QUEUE_TIMEOUT_S)

    monkeypatch.setattr(aa, "_queue_cli", boom)
    run = aa.run_lane_via_queue("db", lambda: sqlite3.connect(":memory:"))
    errors = run("beatgrid", "own_beatgrid.backfill", FIRST)
    assert errors == dict.fromkeys(FIRST, TIMEOUT)
    assert aa._batch_timed_out(FIRST, errors), "if the drain cannot recognize the runner's own timeout then broken"
    assert not aa._batch_timed_out(FIRST[:1], {FIRST[0]: TIMEOUT}), "a lone track is failed, never set aside again"
    assert not aa._batch_timed_out(FIRST, {**errors, FIRST[0]: "DecodeError: bad frame"})


#-----------------------------------------------------------------------------
# a deck-loaded track, and a lane that closes while tracks are set aside
#-----------------------------------------------------------------------------
HOST_CAUSE = "RuntimeError: Requested resampling engine is unavailable"


def test_a_deck_loaded_set_aside_track_is_retried_before_any_other_work() -> None:
    """[if] a set-aside track is loaded on a deck [then] its retry is the very next run."""
    world = _world(set(FIRST))
    drain = world.drain()
    at = _tick_to_first_beatgrid(world, drain)
    drain.bump(FIRST[2])
    drain.tick()
    assert world.lane_runs[at + 1] == ("beatgrid", [FIRST[2]]), (
        "if a deck-loaded set-aside track waits behind the rest of the library then broken"
    )
    drain.tick()
    assert world.lane_runs[at + 2] == ("loudness", REST[: aa.LANE_CHUNK]), (
        "if the set-aside tracks nobody loaded jump the queue too then broken"
    )


def test_a_deck_loaded_track_goes_first_across_every_set_aside_lane() -> None:
    """[if] two lanes hold set-aside tracks [then] the bumped one is retried first, whichever lane holds it."""
    early, late, loaded = TRACKS[0], TRACKS[1], TRACKS[2]
    world = World(list(TRACKS))
    world.strips = set(world.present)
    for lane, _backend in aa.LANE_ORDER:
        world.done[lane] = set(TRACKS)
    world.done["loudness"] -= {early}
    world.done["beatgrid"] -= {late, loaded}
    world.done["key"] -= {late, loaded}
    drain = world.drain()
    drain._lane_set_aside["loudness"] = [early]
    drain._lane_set_aside["beatgrid"] = [late, loaded]
    drain.bump(loaded)
    drain.tick()
    assert world.lane_runs == [("beatgrid", [loaded])], (
        "if an earlier lane's unbumped track is retried before a deck-loaded one then broken"
    )
    drain.tick()
    drain.tick()
    assert world.lane_runs[1:] == [("key", [loaded]), ("loudness", [early])], (
        "if the unbumped retries leave lane order then broken"
    )


def test_a_lane_that_closes_fails_its_set_aside_tracks_by_name() -> None:
    """[if] a lane goes unavailable with tracks set aside [then] each ends failed with that reason."""
    world = World(list(TRACKS))
    world.strips = set(world.present)

    def run_lane(lane: str, _backend: str, ids: list[str]) -> dict[str, str]:
        world.lane_runs.append((lane, list(ids)))
        if lane == "beatgrid":
            return dict.fromkeys(ids, TIMEOUT if ids == FIRST else HOST_CAUSE)
        world.done[lane].update(ids)
        return {}

    world.run_lane = run_lane  # type: ignore[method-assign]
    drain = world.drain()
    _run_to_green(drain)
    cov = drain.refresh_coverage()["lanes"]["beatgrid"]
    assert cov["unavailable"] == HOST_CAUSE, "the control: the lane did close on the host cause"
    assert drain._lane_set_aside["beatgrid"] == [], "if a closed lane keeps tracks set aside forever then broken"
    closed = f"lane unavailable on this host: {HOST_CAUSE}"
    assert cov["failed_reasons"].get(closed) == len(FIRST), (
        "if a set-aside track of a closed lane does not end failed by name then broken"
    )
    assert [ids for lane, ids in world.lane_runs if lane == "beatgrid" and len(ids) == 1] == [], (
        "if a closed lane still retries its set-aside tracks then broken"
    )
    drain.retry_failed()
    assert drain.coverage()["lanes"] is not None and not drain._lane_failed["beatgrid"], (
        "if a retry cannot bring those tracks back then broken"
    )
