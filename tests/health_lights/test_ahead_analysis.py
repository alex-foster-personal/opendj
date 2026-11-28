"""The ahead-of-time analysis drain (NATIVE-21): selection, order, yield, coverage.

Regression lines:
  - if the drain runs anything while a deck plays then broken
  - if a lane batch runs while a present unmapped track lacks a strip then broken
  - if the first tracks wait for loudness on every track before beatgrid/key then broken
  - if one track's lanes run out of LANE_ORDER then broken
  - if a key batch includes a track that still lacks beatgrid then broken
  - if a key batch includes a later track whose earliest lane is still loudness then broken
  - if an unavailable beatgrid lets a track that lacks it into key then broken
  - if a per-track beatgrid error leaves key unrun and the drain green then broken
  - if a bumped track is not selected first then broken
  - if a complete library still enqueues work then broken
  - if a host-wide lane failure is retried per track then broken
  - if coverage miscounts done / missing / failed then broken
  - if a lane run that yielded to playback after its wait fails its tracks, or
    the tick reports it as a run, then broken
  - if a halted drain forks another queue CLI (the quit's SIGTERM ended the
    last one) then that CLI outlives the engine -> broken

[if] the drain runs work while a deck plays or out of lane order [then] fail, [else stop].
"""
from __future__ import annotations

import functools
import logging
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

import pytest

from apps.shared.state import db as state_db
from apps.shared.state.ingest import tag_refresh
from apps.shared.state.writer import StateWriter
from apps.webui.server import ahead_analysis as aa
from apps.webui.server import ingest_enrichment
from tests.health_lights.test_ahead_analysis_live_engine import engine_log_text

pytestmark = pytest.mark.requirement("NATIVE-21")


class World:
    """Injected sources: a library in memory, the seams the engine fills."""

    def __init__(self, present: list[str], mapped: set[str] | None = None) -> None:
        self.present = present
        self.mapped = mapped or set()
        self.strips: set[str] = set()
        self.done: dict[str, set[str]] = {lane: set() for lane, _b in aa.LANE_ORDER}
        self.playing = False
        self.lane_runs: list[tuple[str, list[str]]] = []
        self.strip_runs: list[str] = []
        self.lane_error: str | None = None
        self.blank: set[str] = set()
        self.unreadable: set[str] = set()
        self.declined: dict[str, dict[str, str]] = {lane: {} for lane, _b in aa.LANE_ORDER}
        self.tag_runs: list[str] = []
        #: Lane runs still to yield, as a run that won the gate with a deck playing does.
        self.yields = 0

    def refresh_tags(self, sid: str) -> bool:
        self.tag_runs.append(sid)
        if sid in self.unreadable:
            return False
        self.blank.discard(sid)
        return True

    def write_strip(self, sid: str) -> None:
        self.strip_runs.append(sid)
        self.strips.add(sid)

    def run_lane(self, lane: str, _backend: str, ids: list[str]) -> dict[str, str]:
        self.lane_runs.append((lane, list(ids)))
        if self.yields:
            self.yields -= 1
            raise aa.LaneRunYielded("a deck started playing while this run waited")
        if self.lane_error is not None:
            return dict.fromkeys(ids, self.lane_error)
        self.done[lane].update(ids)
        return {}

    def drain(self) -> aa.AheadDrain:
        return aa.AheadDrain(
            aa.AheadSources(
                present_fn=lambda: list(self.present),
                mapped_fn=lambda ids: self.mapped & set(ids),
                has_strip_fn=lambda sid: sid in self.strips,
                write_strip_fn=self.write_strip,
                done_fn=lambda lane, _backend: set(self.done[lane]),
                run_lane_fn=self.run_lane,
                playing_fn=lambda: self.playing,
                blank_tags_fn=lambda: set(self.blank),
                refresh_tags_fn=self.refresh_tags,
                declined_fn=lambda lane, _backend: dict(self.declined[lane]),
            )
        )


def _run_to_green(drain: aa.AheadDrain, limit: int = 200) -> list[str]:
    outcomes = []
    for _ in range(limit):
        outcome = drain.tick()
        outcomes.append(outcome)
        if outcome == "green":
            return outcomes
    raise AssertionError(f"never green: {outcomes[-5:]}")


def test_playing_deck_runs_nothing() -> None:
    """[if] a deck is playing [then] the tick runs no strip and no lane, [else stop]."""
    world = World(["a", "b"])
    world.playing = True
    drain = world.drain()
    assert drain.tick() == "paused_playing"
    assert world.strip_runs == [] and world.lane_runs == []


def test_a_lane_run_that_yielded_after_its_wait_pauses_the_tick_and_fails_nothing() -> None:
    """[if] the lane run yields to a deck that started playing during its wait [then] the
    tick reports paused_playing and the next idle tick runs the same tracks, [else stop]."""
    world = World(["a", "b"])
    world.strips = {"a", "b"}
    world.yields = 1
    drain = world.drain()
    assert drain.tick() == "paused_playing"
    assert drain.tick() == "ran:loudness"
    [(lane, yielded), (_, rerun)] = world.lane_runs[:2]
    assert lane == "loudness" and sorted(rerun) == sorted(yielded) == ["a", "b"]
    assert drain.status().unavailable == {}


def test_strips_before_any_lane_and_mapped_skipped() -> None:
    """[if] an unmapped track lacks a strip [then] no lane runs first, [else stop]."""
    world = World(["a", "b", "c", "r"], mapped={"r"})
    drain = world.drain()
    assert drain.tick() == "ran:strip"
    assert drain.tick() == "ran:strip"
    assert sorted(world.strip_runs) == ["a", "b", "c"]
    assert world.lane_runs == []
    assert "r" not in world.strip_runs


@pytest.mark.requirement("NATIVE-25")
def test_tracks_finish_every_lane_before_later_tracks_start() -> None:
    """[if] beatgrid/key wait for loudness on every track [then] broken, [else stop].

    demon-llama, Wed 7 Oct 2026: lane-major order left a 1274-track import
    at loudness 444 of 1274 after 85 min with no beatgrid or key at all.
    """
    world = World([f"t{i}" for i in range(10)])
    _run_to_green(world.drain())
    order = [lane for lane, _b in aa.LANE_ORDER]
    first_chunk = [f"t{i}" for i in range(aa.LANE_CHUNK)]
    assert world.lane_runs[: len(order)] == [(lane, first_chunk) for lane in order]
    for sid in world.present:
        lanes_for_track = [lane for lane, ids in world.lane_runs if sid in ids]
        assert lanes_for_track == order, f"if {sid}'s lanes run out of LANE_ORDER then broken: {lanes_for_track}"


@pytest.mark.requirement("NATIVE-29")
def test_beatgrid_and_key_before_waveform() -> None:
    """[if] a library is drained [then] beatgrid and key run before waveform, [else stop]."""
    world = World([f"t{i}" for i in range(10)])
    _run_to_green(world.drain())
    order = [lane for lane, _b in aa.LANE_ORDER]
    assert order.index("beatgrid") < order.index("waveform")
    assert order.index("key") < order.index("waveform")
    for sid in world.present:
        lanes_for_track = [lane for lane, ids in world.lane_runs if sid in ids]
        beat = lanes_for_track.index("beatgrid")
        key = lanes_for_track.index("key")
        wave = lanes_for_track.index("waveform")
        assert beat < wave and key < wave, (
            f"if {sid} runs waveform before beatgrid or key then broken: {lanes_for_track}"
        )



@pytest.mark.requirement("NATIVE-25")
def test_lane_major_order_is_refused_by_next_lane_work() -> None:
    """[if] later tracks still lack loudness [then] they stay out of the beatgrid chunk, [else stop]."""
    present = ["a", "b", "c"]
    missing = {"loudness": ["b", "c"], "waveform": ["b", "c"], "beatgrid": ["a", "b", "c"], "key": ["a", "b", "c"]}
    # b and c still lack loudness, so they must not ride in a's beatgrid chunk.
    assert aa.next_lane_work(present, missing, {}, {}, []) == ("beatgrid", ["a"])
    # the overshoot control: within one track, cheap lanes still come first
    missing["loudness"] = ["a", "b", "c"]
    cheapest = aa.next_lane_work(present, missing, {}, {}, [])
    assert cheapest is not None and cheapest[0] == "loudness"
    # a bumped late track jumps the queue for its own earliest lane
    assert aa.next_lane_work(present, {"key": ["a", "c"], "loudness": ["c"]}, {}, {}, ["c"]) == ("loudness", ["c"])


@pytest.mark.requirement("NATIVE-25")
def test_a_key_chunk_omits_a_later_track_whose_earliest_lane_is_loudness() -> None:
    """[if] key is selected for a while b still lacks loudness [then] b stays out, [else stop]."""
    present = ["a", "b"]
    # a is missing only key. b has beatgrid already and lacks loudness and key.
    missing = {"loudness": ["b"], "key": ["a", "b"]}
    assert aa.next_lane_work(present, missing, {}, {}, []) == ("key", ["a"])
    # b's own earliest lane is loudness, and that is what runs when b is first.
    assert aa.next_lane_work(["b"], {"loudness": ["b"], "key": ["b"]}, {}, {}, []) == ("loudness", ["b"])


@pytest.mark.requirement("NATIVE-25")
def test_a_key_chunk_omits_tracks_that_still_lack_beatgrid() -> None:
    """[if] a later key candidate still lacks beatgrid [then] it is left out, [else stop]."""
    present = ["a", "b", "c"]
    # a is ready for key; b and c still lack the beatgrid key reads.
    missing = {"beatgrid": ["b", "c"], "key": ["a", "b", "c"]}
    assert aa.next_lane_work(present, missing, {}, {}, []) == ("key", ["a"])
    # a track that already has beatgrid still rides in the same chunk
    missing = {"beatgrid": ["c"], "key": ["a", "b", "c"]}
    assert aa.next_lane_work(present, missing, {}, {}, []) == ("key", ["a", "b"])
    # nobody is ready for key, so the predecessor lane runs instead
    missing = {"beatgrid": ["a", "b"], "key": ["a", "b", "c"]}
    assert aa.next_lane_work(present, missing, {}, {}, []) == ("beatgrid", ["a", "b"])


@pytest.mark.requirement("NATIVE-25")
def test_an_unavailable_beatgrid_keeps_key_off_tracks_that_lack_it() -> None:
    """[if] beatgrid is unavailable [then] key skips tracks that still lack it, [else stop]."""
    present = ["a", "b", "c"]
    # a already has beatgrid. b and c do not. The beatgrid lane cannot run.
    missing = {"beatgrid": ["b", "c"], "key": ["a", "b", "c"]}
    got = aa.next_lane_work(present, missing, {}, {"beatgrid": "host down"}, [])
    assert got == ("key", ["a"])
    missing = {"beatgrid": ["a", "b"], "key": ["a", "b"]}
    assert aa.next_lane_work(["a", "b"], missing, {}, {"beatgrid": "host down"}, []) is None


@pytest.mark.requirement("NATIVE-25")
def test_a_terminal_beatgrid_failure_does_not_strand_key() -> None:
    """[if] beatgrid failed for a track and key never runs [then] broken, [else stop]."""
    present = ["a", "b"]
    missing = {"beatgrid": ["a", "b"], "key": ["a", "b"]}
    # a's beatgrid is terminal, so key may run for a. b still lacks beatgrid.
    assert aa.next_lane_work(present, missing, {"beatgrid": ["a"]}, {}, []) == ("key", ["a"])
    # overshoot: without a terminal failure the predecessor still runs
    assert aa.next_lane_work(present, missing, {}, {}, []) == ("beatgrid", ["a", "b"])
    # a failed predecessor does not drop that track from the key chunk
    assert aa.next_lane_work(
        present, {"beatgrid": ["b"], "key": ["a", "b"]}, {"beatgrid": ["b"]}, {}, []
    ) == ("key", ["a", "b"])


@pytest.mark.requirement("NATIVE-25")
def test_drain_runs_key_after_a_per_track_beatgrid_error() -> None:
    """[if] one track's beatgrid errors and the drain goes green with key absent [then] broken, [else stop]."""
    world = World(["a"])
    world.strips = {"a"}
    world.done["loudness"] = {"a"}
    world.done["waveform"] = {"a"}

    def run_lane(lane: str, _backend: str, ids: list[str]) -> dict[str, str]:
        world.lane_runs.append((lane, list(ids)))
        if lane == "beatgrid":
            return {"a": "OwnBeatgridError: grid fit failed"}
        world.done[lane].update(ids)
        return {}

    world.run_lane = run_lane  # type: ignore[method-assign]
    drain = world.drain()
    assert drain.tick() == "ran:beatgrid"
    assert drain.tick() == "ran:key"
    assert world.lane_runs == [("beatgrid", ["a"]), ("key", ["a"])]
    assert drain.tick() == "green"


def test_engine_log_text_reads_utf8_on_python_311(tmp_path: Path) -> None:
    """[if] the log reader raises TypeError on Python 3.11 [then] broken, [else stop]."""
    log = tmp_path / "engine.log"
    log.write_bytes(b"beatgrid ok\n")
    assert engine_log_text(log) == "beatgrid ok\n"


def test_complete_library_enqueues_nothing() -> None:
    """[if] every lane and strip is current [then] a tick enqueues nothing, [else stop]."""
    world = World(["a", "b"])
    world.strips = {"a", "b"}
    for lane in world.done:
        world.done[lane] = {"a", "b"}
    assert world.drain().tick() == "green"
    assert world.lane_runs == [] and world.strip_runs == []


def test_bumped_track_goes_first() -> None:
    """[if] a track is bumped [then] it is the next strip and lane target, [else stop]."""
    world = World([f"t{i}" for i in range(10)])
    drain = world.drain()
    drain.bump("t9")
    drain.tick()
    assert world.strip_runs[0] == "t9"
    world.strips = set(world.present)
    drain.tick()
    assert world.lane_runs[0][1][0] == "t9"


@pytest.mark.requirement("ENRICH-06")
def test_an_ingest_batch_runs_ahead_of_the_library_but_behind_a_deck_bump() -> None:
    """[if] a batch is prioritised [then] its tracks get every lane before older tracks, a deck bump still first."""
    world = World([f"t{i}" for i in range(10)])
    world.strips = set(world.present)
    drain = world.drain()
    drain.prioritize(["t7", "t8"])
    drain.tick()
    assert world.lane_runs[0][1][:2] == ["t7", "t8"]
    drain.bump("t3")
    drain.tick()
    assert world.lane_runs[1][1][0] == "t3"


@pytest.mark.requirement("ENRICH-09")
def test_retry_failed_for_forgets_only_those_tracks() -> None:
    """[if] a rerun names tracks [then] only their failures are forgotten."""
    world = World(["a", "b"])
    world.strips = set(world.present)
    world.run_lane = lambda lane, _b, ids: {sid: f"no audio stream in {sid}.mp3" for sid in ids}  # type: ignore[method-assign]
    drain = world.drain()
    _run_to_green(drain)
    assert set(drain.failures()["loudness"]) == {"a", "b"}
    drain.retry_failed_for(["a"])
    assert set(drain.failures()["loudness"]) == {"b"}


def _world_with_a_failed_strip() -> tuple[World, aa.AheadDrain]:
    world = World(["a", "b"])
    world.write_strip = world.strip_runs.append  # type: ignore[method-assign]  # writes nothing
    drain = world.drain()
    drain.tick()
    return world, drain


def test_strip_failed_among_names_a_failed_strip_until_retry_for() -> None:
    """[if] a failed strip decode is not named, or is still named after retry_failed_for [then] fail, [else stop]."""
    _world, drain = _world_with_a_failed_strip()
    assert drain.strip_failed_among(["a", "zz"]) == {"a"}
    drain.retry_failed_for(["a"])
    assert drain.strip_failed_among(["a", "b"]) == {"b"}


def test_strip_failed_among_is_empty_after_retry_failed() -> None:
    """[if] retry_failed leaves a strip failure named [then] fail, [else stop]."""
    _world, drain = _world_with_a_failed_strip()
    assert drain.strip_failed_among(["a", "b"]) == {"a", "b"}
    drain.retry_failed()
    assert drain.strip_failed_among(["a", "b"]) == set()


def test_front_first_keeps_order() -> None:
    """[if] ids are reordered by a bump [then] only the bumped id moves, [else stop]."""
    assert aa.front_first(["a", "b", "c"], ["c"]) == ["c", "a", "b"]
    assert aa.front_first(["a", "b"], ["zz"]) == ["a", "b"]


def test_host_wide_lane_failure_is_named_once() -> None:
    """[if] a whole chunk fails one way [then] the lane is unavailable, once, [else stop]."""
    world = World([f"t{i}" for i in range(8)])
    world.strips = set(world.present)
    world.lane_error = "Requested resampling engine is unavailable"
    drain = world.drain()
    _run_to_green(drain)
    assert [lane for lane, _ids in world.lane_runs] == ["loudness", "beatgrid", "waveform"]
    cov = drain.refresh_coverage()
    assert cov["lanes"]["beatgrid"]["unavailable"] == "Requested resampling engine is unavailable"
    assert cov["lanes"]["key"]["unavailable"] is None
    assert cov["lanes"]["key"]["missing"] == len(world.present)


def test_coverage_counts() -> None:
    """[if] coverage is asked [then] done + missing + failed equals total, [else stop]."""
    counts = aa.coverage_counts(["a", "b", "c", "d"], {"a", "zz"}, {"b": "boom", "a": "old"})
    assert counts == {
        "total": 4, "done": 1, "missing": 2, "failed": 1, "failed_reasons": {"boom": 1},
    }


def test_coverage_reports_progress() -> None:
    """[if] strips are written [then] the strip lane's done count rises, [else stop]."""
    world = World(["a", "b", "r"], mapped={"r"})
    drain = world.drain()
    assert drain.refresh_coverage()["lanes"]["strip"]["missing"] == 2
    drain.tick()
    strip = drain.refresh_coverage()["lanes"]["strip"]
    assert strip["done"] == 2 and strip["total"] == 2


def test_arm_is_a_fail_fast_enum() -> None:
    """[if] MUSIC_DJ_AHEAD_ANALYSIS is unset, " ON ", "off", or "maybe" [then] arm / arm / disarm / ValueError naming the var, [else stop]."""
    assert aa.arm_from_environ({}) is True
    assert aa.arm_from_environ({aa.AHEAD_ENV: " ON "}) is True
    assert aa.arm_from_environ({aa.AHEAD_ENV: "off"}) is False
    with pytest.raises(ValueError, match=aa.AHEAD_ENV):
        aa.arm_from_environ({aa.AHEAD_ENV: "maybe"})




def test_per_track_failures_do_not_close_the_lane() -> None:
    """[if] tracks in a chunk fail for different reasons [then] the lane stays open, [else stop]."""
    world = World([f"t{i}" for i in range(4)])
    world.strips = set(world.present)

    def run_lane(lane: str, _backend: str, ids: list[str]) -> dict[str, str]:
        world.lane_runs.append((lane, list(ids)))
        return {sid: f"TrackVanished: {sid}" for sid in ids}

    world.run_lane = run_lane  # type: ignore[method-assign]
    drain = world.drain()
    drain.tick()
    cov = drain.refresh_coverage()["lanes"]["loudness"]
    assert cov["unavailable"] is None
    assert cov["failed"] == 4 and cov["missing"] == 0


def test_same_host_cause_with_different_files_closes_the_lane() -> None:
    """[if] every track fails one way, filenames aside [then] the lane is named unavailable, [else stop]."""
    world = World([f"t{i}" for i in range(4)])
    world.strips = set(world.present)
    cause = "Requested resampling engine is unavailable"

    def run_lane(lane: str, _backend: str, ids: list[str]) -> dict[str, str]:
        world.lane_runs.append((lane, list(ids)))
        return {sid: f"TrackUnreadable: {sid}.mp3: ffmpeg exited 234 decoding PCM: x ... {cause}" for sid in ids}

    world.run_lane = run_lane  # type: ignore[method-assign]
    drain = world.drain()
    drain.tick()
    unavailable = drain.refresh_coverage()["lanes"]["loudness"]["unavailable"]
    assert unavailable == f"TrackUnreadable: {cause}"
    assert aa.reason_kind("TrackVanished: /a/b.mp3 was gone") == "TrackVanished: /a/b.mp3 was gone"


def test_failed_run_names_its_exception_line() -> None:
    """[if] a queue run dies with a traceback [then] the reason is its exception line, [else stop]."""
    text = "Traceback\n  File x\nBackendNotAvailable: no checkpoint\n  hint: set MDT_FFMPEG at one."
    assert aa._last_line(text) == "BackendNotAvailable: no checkpoint"


def test_failed_run_unwraps_the_cli_error_message() -> None:
    """[if] the queue CLI prints a wrapped [ERROR] [then] the reason is that message, [else stop]."""
    text = "[ERROR] backend 'x' is not available\non this host: BackendNotAvailable: no\nsoxr"
    assert aa._last_line(text) == "backend 'x' is not available on this host: BackendNotAvailable: no soxr"


def test_queue_argparse_failure_reason_kind_stays_verbatim() -> None:
    """[if] queue exit cites an argparse flag [then] reason_kind keeps it whole, [else stop]."""
    flag = "--issue-13247-invalid-flag"
    reason = f"queue run exit 2: usage: prog [-h] error: unrecognized arguments: {flag}"
    kind = aa.reason_kind(reason)
    assert kind == reason
    assert flag in kind
    assert kind != "queue run exit 2: error"


@pytest.mark.parametrize(
    ("out", "err", "expected", "absent"),
    [
        (
            "[ERROR] no Beat This! checkpoint is provisioned on this host\n",
            "analysis pool startup: chose 4 worker(s)\n",
            "no Beat This! checkpoint is provisioned",
            "pool startup",
        ),
        (
            "{\"batch_id\": \"b1\"}\n",
            "analysis pool startup: chose 4 worker(s)\nValueError: boom\n",
            "ValueError: boom",
            "batch_id",
        ),
        (
            "[ERROR] no Beat This! checkpoint is provisioned\n",
            "analysis pool startup: chose 4 worker(s)\n[ERROR] the lease is held\n",
            "the lease is held",
            "checkpoint",
        ),
    ],
    ids=["stdout-refusal", "stderr-error", "stderr-refusal"],
)
def test_failed_queue_run_uses_the_error_stream(
    out: str,
    err: str,
    expected: str,
    absent: str,
) -> None:
    """[if] a queue run fails [then] its refusal wins only over stderr log lines, [else stop]."""
    reason = aa._last_line(aa._failure_text(out, err))
    assert expected in reason, f"if a log line replaces the CLI reason then broken: {reason}"
    assert absent not in reason, reason


def test_writer_that_leaves_no_strip_is_not_looped() -> None:
    """[if] a strip write succeeds but no strip appears [then] it is failed once, [else stop]."""
    world = World(["a"])
    world.write_strip = world.strip_runs.append  # type: ignore[method-assign,assignment]
    drain = world.drain()
    drain.tick()
    drain.tick()
    assert world.strip_runs == ["a"]
    assert drain.refresh_coverage()["lanes"]["strip"]["failed"] == 1


def test_never_read_tags_are_refreshed_before_any_strip() -> None:
    """[if] a present row was never tag-read [then] it is re-read before strips, [else stop]."""
    world = World(["a", "b", "c"])
    world.blank = {"b", "gone"}
    drain = world.drain()
    assert drain.tick() == "ran:tags"
    assert world.tag_runs == ["b"], "if an absent row or a read row is re-read then broken"
    assert world.strip_runs == [], "if strips run before never-read tags then broken"
    assert drain.tick() == "ran:strip"


def test_a_still_unreadable_file_is_tried_once_not_looped() -> None:
    world = World(["a"])
    world.blank = {"a"}
    world.unreadable = {"a"}
    drain = world.drain()
    _run_to_green(drain)
    assert world.tag_runs == ["a"], "if an unreadable file is re-read every tick then broken"
    tags = drain.refresh_coverage()["lanes"]["tags"]
    assert tags["failed"] == 1 and tags["failed_reasons"] == {"the file still reads no tags or no duration": 1}


def test_a_busy_state_db_defers_the_tag_read_instead_of_failing_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] tag open_rw hits SQLITE_BUSY [then] defer not per-track fail, [else stop].

    Live on demon-llama: one boot-time 'database is locked' was recorded as
    that track's verdict and never retried.
    """
    world = World(["a"], mapped={"a"})
    world.blank = {"a"}
    db_path = tmp_path / "state.db"
    audio_fixture = Path(__file__).resolve().parents[1] / "fixtures" / "phase7-dedup" / "other-silent-intro.mp3"
    setup = state_db.open_rw(db_path)
    setup.execute(
        "INSERT INTO tracks (stable_id, stable_id_tier, title, artists_json, file_path, "
        "created_at, updated_at) VALUES (?, 'inferred', ?, '[]', ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
        ("a", audio_fixture.stem, str(audio_fixture)),
    )
    setup.commit()
    setup.close()
    monkeypatch.setattr(state_db, "open_rw", functools.partial(state_db.open_rw, busy_timeout_s=0.2))

    def refresh_tags(sid: str) -> bool:
        world.tag_runs.append(sid)
        conn = state_db.open_rw(db_path)
        try:
            rows = tag_refresh.blank_rows(conn, [sid])
            if not rows:
                world.blank.discard(sid)
                return True
            writer = StateWriter(conn, actor="ahead-analysis-tags")
            try:
                ok = tag_refresh.refresh_row(writer, rows[0])
            finally:
                writer.close()
            if ok:
                world.blank.discard(sid)
            return ok
        finally:
            conn.close()

    world.refresh_tags = refresh_tags  # type: ignore[method-assign]
    drain = world.drain()
    holder = sqlite3.connect(str(db_path), isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute("UPDATE schema_meta SET applied_at = applied_at WHERE version = 1")
    try:
        assert drain.tick() == "ran:tags"
        assert world.tag_runs == ["a"]
        assert drain.refresh_coverage()["lanes"]["tags"]["failed"] == 0
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    _run_to_green(drain)
    assert world.tag_runs == ["a", "a"], "if a locked write is not retried then broken"
    assert drain.refresh_coverage()["lanes"]["tags"]["failed"] == 0


def test_a_busy_strip_write_is_not_recorded_as_a_track_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] strip sqlite write hits SQLITE_BUSY [then] not a strip fail, [else stop]."""
    world = World(["a"])
    db_path = tmp_path / "state.db"
    state_db.open_rw(db_path).close()
    monkeypatch.setattr(state_db, "open_rw", functools.partial(state_db.open_rw, busy_timeout_s=0.2))

    def write_strip(sid: str) -> None:
        world.strip_runs.append(sid)
        conn = state_db.open_rw(db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE schema_meta SET applied_at = applied_at WHERE version = 1")
            conn.execute("COMMIT")
        finally:
            conn.close()
        world.strips.add(sid)

    world.write_strip = write_strip  # type: ignore[method-assign]
    drain = world.drain()
    holder = sqlite3.connect(str(db_path), isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute("UPDATE schema_meta SET applied_at = applied_at WHERE version = 1")
    try:
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            drain.tick()
        assert world.strip_runs == ["a"]
        assert drain.refresh_coverage()["lanes"]["strip"]["failed"] == 0
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert drain.tick() == "ran:strip"
    assert "a" in world.strips
    assert drain.refresh_coverage()["lanes"]["strip"]["failed"] == 0


def test_a_declined_key_is_counted_apart_from_done_and_never_rerun() -> None:
    """[if] a key record declined (no_tonal_center) [then] coverage says declined, not done, [else stop]."""
    world = World(["a", "b"])
    world.strips = {"a", "b"}
    for lane in world.done:
        world.done[lane] = {"a", "b"}
    world.declined["key"] = {"b": "no_tonal_center: ambiguous_margin"}
    drain = world.drain()
    assert drain.tick() == "green", "if a declined record is re-run then broken"
    key = drain.refresh_coverage()["lanes"]["key"]
    assert (key["done"], key["declined"], key["missing"]) == (1, 1, 0)
    assert key["declined_reasons"] == {"no_tonal_center: ambiguous_margin": 1}


#-----------------------------------------------------------------------------
# one track never closes a lane (demon-llama, Fri 2 to Mon 5 Oct 2026)
#-----------------------------------------------------------------------------
#: What a queue run that one track aborts reports for EVERY id in its chunk.
RUN_ABORT = (
    "queue run exit 5: beatgrid.beats[545].t is 268.11095, beyond the record's duration_s 268.1"
)


def _one_bad_track_world(bad: str) -> World:
    """A run containing ``bad`` aborts and every id in it gets the same fallback reason."""
    world = World([f"t{i}" for i in range(4)])
    world.strips = set(world.present)

    def run_lane(lane: str, _backend: str, ids: list[str]) -> dict[str, str]:
        world.lane_runs.append((lane, list(ids)))
        if bad in ids:
            return dict.fromkeys(ids, RUN_ABORT)
        world.done[lane].update(ids)
        return {}

    world.run_lane = run_lane  # type: ignore[method-assign]
    return world


def test_one_track_that_aborts_its_run_fails_alone_and_the_lane_stays_open() -> None:
    """[if] one track aborts a chunk's run [then] only it fails, the lane stays open, [else stop]."""
    world = _one_bad_track_world("t2")
    drain = world.drain()
    drain.tick()
    cov = drain.refresh_coverage()["lanes"]["loudness"]
    assert cov["unavailable"] is None, "if one track's abort closes the lane then broken"
    assert cov["failed"] == 1 and cov["done"] == 3, "if siblings of the bad track are not produced then broken"
    assert world.lane_runs[1:] == [("loudness", [sid]) for sid in world.present]


def test_a_shared_reason_every_track_reproduces_alone_closes_the_lane() -> None:
    """[if] every track alone fails one unknown way [then] the lane is unavailable once, [else stop]."""
    world = World([f"t{i}" for i in range(8)])
    world.strips = set(world.present)
    world.lane_error = "BackendNotAvailable: no checkpoint"
    drain = world.drain()
    _run_to_green(drain)
    cov = drain.refresh_coverage()["lanes"]
    closed = ("loudness", "waveform", "beatgrid")
    assert all(cov[lane]["unavailable"] == world.lane_error for lane in closed)
    # key did not run: an unavailable beatgrid is not a per-track failure
    assert cov["key"]["unavailable"] is None
    assert cov["key"]["missing"] == len(world.present)
    assert all(lane != "key" for lane, _ids in world.lane_runs)
    # one chunk plus its four solo reruns per closed lane, then never again
    assert len(world.lane_runs) == len(closed) * (1 + aa.LANE_CHUNK)


def test_queue_argparse_failure_lane_unavailable_keeps_diagnostic() -> None:
    """[if] each solo run gets an argparse queue exit [then] LANE_UNAVAILABLE names the flag, [else stop]."""
    flag = "--issue-13247-invalid-flag"
    lane_error = f"queue run exit 2: error: unrecognized arguments: {flag}"
    world = World([f"t{i}" for i in range(4)])
    world.strips = set(world.present)
    world.lane_error = lane_error
    drain = world.drain()
    _run_to_green(drain)
    cov = drain.refresh_coverage()["lanes"]
    closed = ("loudness", "waveform", "beatgrid")
    assert all(cov[lane]["unavailable"] == lane_error for lane in closed)
    warnings = ingest_enrichment.capability_warnings(
        drain_running=True,
        unavailable=drain.status().unavailable,
        artwork_online=True,
        ai_missing_keys=[],
    )
    lane_warnings = [warning for warning in warnings if warning.code == "LANE_UNAVAILABLE"]
    assert lane_warnings
    assert all(flag in warning.message for warning in lane_warnings)
    assert all("chose " not in warning.message for warning in lane_warnings)


def test_solo_reruns_stop_when_a_deck_starts_playing() -> None:
    """[if] a deck starts during the solo reruns [then] no further track runs, [else stop]."""
    world = _one_bad_track_world("t0")

    def run_lane(lane: str, _backend: str, ids: list[str]) -> dict[str, str]:
        world.lane_runs.append((lane, list(ids)))
        world.playing = True
        return dict.fromkeys(ids, RUN_ABORT)

    world.run_lane = run_lane  # type: ignore[method-assign]
    drain = world.drain()
    drain.tick()
    assert world.lane_runs == [("loudness", ["t0", "t1", "t2", "t3"])]
    assert drain.refresh_coverage()["lanes"]["loudness"]["unavailable"] is None


#-----------------------------------------------------------------------------
# a busy tick never wedges coverage or the drain (silver, Mon 5 Oct 2026)
#-----------------------------------------------------------------------------
FAST_BUDGETS = {name: 0.3 for name in aa.PHASE_BUDGETS_S}
#: How long a gated stand-in holds before giving up. Every test sets its gate
#: in a `finally`, on a failing assertion too, so this only bounds a leaked
#: thread (Sol P1 4398029476). It was
#: 5 s, which a starved CI runner outlasted (#6826, Sat 17 Oct 2026: the hung
#: tag read returned on its own mid-test, read the track's tags, and the
#: timed-out reason the test asserts was never recorded).
GATE_HOLD_S = 60.0


def test_coverage_answers_from_the_snapshot_while_a_tick_is_stuck() -> None:
    """[if] a tick is stuck in a source [then] coverage still answers at once, [else stop]."""
    world = World(["a", "b"])
    gate = threading.Event()
    drain = world.drain()
    drain.refresh_coverage()
    drain._src.present_fn = lambda: (gate.wait(GATE_HOLD_S), list(world.present))[1]  # type: ignore[misc]
    ticker = threading.Thread(target=drain.tick)
    ticker.start()
    try:
        started = time.monotonic()
        cov = drain.coverage()
        took = time.monotonic() - started
    finally:
        gate.set()
        ticker.join(5)
    assert took < 0.2, f"if coverage waits on a stuck tick then broken (took {took:.2f} s)"
    assert cov["present"] == 2 and cov["computed_at"] is not None


def test_coverage_before_any_snapshot_says_so() -> None:
    """[if] coverage was never computed [then] it says computed_at None, not zeros, [else stop]."""
    cov = World(["a"]).drain().coverage()
    assert cov["computed_at"] is None and cov["lanes"] == {} and cov["present"] is None


def test_a_phase_past_its_budget_is_named_and_fails_only_its_track(caplog: pytest.LogCaptureFixture) -> None:
    """[if] a tag read hangs [then] that track fails by name and the drain moves on, [else stop]."""
    world = World(["a", "b"])
    world.blank = {"a"}
    gate = threading.Event()
    real = world.refresh_tags

    def hang(sid: str) -> bool:
        gate.wait(GATE_HOLD_S)
        return real(sid)

    world.refresh_tags = hang  # type: ignore[method-assign]
    drain = aa.AheadDrain(world.drain()._src, phase_budgets_s=FAST_BUDGETS)
    try:
        with caplog.at_level(logging.WARNING):
            assert drain.tick() == "timeout:tags"
        assert "phase tags exceeded its 0.3 s budget on a" in caplog.text, "if the stuck phase is not named then broken"
        assert drain.tick() == "ran:strip", "if a stuck phase wedges the phases after it then broken"
        reasons = drain.refresh_coverage()["lanes"]["tags"]["failed_reasons"]
    finally:
        # Released on a failing assertion too, so a regression reports at once
        # rather than after the hold (Sol P1 4398029476).
        gate.set()
    assert [why for why in reasons if "timed out" in why], "if the hung track is not failed by name then broken"


def test_an_abandoned_phase_is_never_started_twice() -> None:
    """[if] an abandoned phase is still running [then] the tick waits, never a 2nd copy, [else stop]."""
    world = World(["a"])
    gate = threading.Event()
    calls: list[int] = []

    def stuck() -> list[str]:
        calls.append(1)
        gate.wait(GATE_HOLD_S)
        return ["a"]

    src = world.drain()._src
    src.present_fn = stuck
    drain = aa.AheadDrain(src, phase_budgets_s=FAST_BUDGETS)
    try:
        assert drain.tick() == "timeout:present"
        assert drain.tick() == "waiting:present"
        assert len(calls) == 1, "if an abandoned phase is started again while running then broken"
    finally:
        gate.set()
    time.sleep(0.1)
    drain.tick()
    assert len(calls) == 2, "if a returned phase can never run again then broken"


def test_done_ids_are_read_once_per_lane_per_tick() -> None:
    """[if] a tick plans lane work [then] done_fn runs once per lane, not per track, [else stop]."""
    world = World([f"t{i}" for i in range(50)])
    world.strips = set(world.present)
    calls: list[str] = []
    src = world.drain()._src

    def done_fn(lane: str, _backend: str) -> set[str]:
        calls.append(lane)
        return set(world.done[lane])

    src.done_fn = done_fn
    aa.AheadDrain(src).tick()
    assert len(calls) <= len(aa.LANE_ORDER), f"if done_fn runs per track then broken ({len(calls)} calls)"


def test_a_lane_call_that_times_out_fails_its_tracks_not_the_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a queue call times out [then] each track gets a timeout reason, [else stop]."""
    def boom(args: list[str], db: str, abandon: object = None) -> tuple[int, str, str]:
        raise subprocess.TimeoutExpired(cmd="queue_cli", timeout=aa.QUEUE_TIMEOUT_S)

    monkeypatch.setattr(aa, "_queue_cli", boom)
    run = aa.run_lane_via_queue("db", lambda: sqlite3.connect(":memory:"))
    errors = run("beatgrid", "own_beatgrid.backfill", ["a", "b"])
    assert errors == dict.fromkeys(["a", "b"], "queue call timed out after 900 s")


#-----------------------------------------------------------------------------
# a quit starts no more analysis (W43, INSTALL-36)
#-----------------------------------------------------------------------------
@pytest.mark.requirement("INSTALL-36")
def test_a_quit_during_a_lane_run_starts_no_solo_reruns() -> None:
    """[if] the quit ends a chunk's run [then] no per-track CLI is forked after it, [else stop].

    The quit's SIGTERM kills the running queue CLI, so every track in the
    chunk comes back with the same exit. Read as an ordinary chunk failure,
    that forked one fresh CLI per track, which nothing signaled, and it
    outlived the engine (measured on the real engine quitting mid-analysis).
    """
    world = World([f"t{i}" for i in range(4)])
    world.strips = set(world.present)
    drain = world.drain()

    def run_lane(lane: str, _backend: str, ids: list[str]) -> dict[str, str]:
        world.lane_runs.append((lane, list(ids)))
        drain.halt()  # the engine begins to quit while this run is going
        return dict.fromkeys(ids, "queue run exit -15: Terminated")

    drain._src.run_lane_fn = run_lane
    drain.tick()
    assert world.lane_runs == [("loudness", ["t0", "t1", "t2", "t3"])], (
        f"if a halted drain still reruns the chunk per track then broken: {world.lane_runs}"
    )
    cov = drain.refresh_coverage()["lanes"]["loudness"]
    assert cov["unavailable"] is None and cov["failed"] == 0, (
        f"if the quit's exit is recorded against the tracks then broken: {cov}"
    )


@pytest.mark.requirement("INSTALL-36")
def test_a_halted_drain_starts_no_lane_run() -> None:
    """[if] the drain is halted [then] a tick forks no queue CLI, [else stop]."""
    world = World(["a", "b"])
    world.strips = set(world.present)
    drain = world.drain()
    assert drain.tick().startswith("ran:"), "the control: unhalted, this tick runs a lane"
    drain.halt()
    runs = len(world.lane_runs)
    drain.tick()
    assert len(world.lane_runs) == runs, "if a halted drain still starts a lane run then broken"


@pytest.mark.requirement("INSTALL-36")
def test_a_quit_during_the_solo_reruns_stops_them() -> None:
    """[if] the quit lands between solo reruns [then] no further track runs, [else stop]."""
    world = _one_bad_track_world("t0")
    drain = world.drain()

    def run_lane(lane: str, _backend: str, ids: list[str]) -> dict[str, str]:
        world.lane_runs.append((lane, list(ids)))
        if len(ids) == 1:
            drain.halt()  # the first solo rerun is running when the quit begins
        return dict.fromkeys(ids, RUN_ABORT)

    drain._src.run_lane_fn = run_lane
    drain.tick()
    assert world.lane_runs == [("loudness", ["t0", "t1", "t2", "t3"]), ("loudness", ["t0"])], (
        f"if solo reruns continue after the quit begins then broken: {world.lane_runs}"
    )


def test_a_chunk_of_tracks_with_no_known_duration_fails_them_and_keeps_the_lane_open() -> None:
    """[if] a whole chunk is refused duration_unknown [then] only those tracks fail, the lane stays open, [else stop].

    Silver, Wed 4 Nov 2026: four duration-less tracks closed beatgrid, loudness
    and waveform library-wide, so the Viva ingest never got a grid or a key.
    """
    world = World([f"t{i}" for i in range(8)])
    world.strips = set(world.present)
    bad = {"t0", "t1", "t2", "t3"}
    refusal = "duration_unknown: no positive duration is known for this track"

    def run_lane(lane: str, _backend: str, ids: list[str]) -> dict[str, str]:
        world.lane_runs.append((lane, list(ids)))
        world.done[lane].update(sid for sid in ids if sid not in bad)
        return {sid: refusal for sid in ids if sid in bad}

    world.run_lane = run_lane  # type: ignore[method-assign]
    drain = world.drain()
    _run_to_green(drain)
    cov = drain.refresh_coverage()["lanes"]["loudness"]
    assert cov["unavailable"] is None, "if per-track duration_unknown closes the lane then broken"
    assert cov["done"] == 4 and cov["failed"] == 4, "if tracks after the refused chunk are not produced then broken"


def test_a_chunk_the_runner_skips_as_already_current_keeps_the_lane_open() -> None:
    """[if] every track of a chunk comes back already_current_version [then] the lane stays open, [else stop]."""
    world = World([f"t{i}" for i in range(4)])
    world.strips = set(world.present)
    world.lane_error = "already_current_version"
    drain = world.drain()
    _run_to_green(drain)
    cov = drain.refresh_coverage()["lanes"]
    assert all(cov[lane]["unavailable"] is None for lane in ("loudness", "waveform", "beatgrid")), (
        "if a runner skip closes the lane for the whole library then broken"
    )


@pytest.mark.requirement("LIBM-9689")
def test_ingested_tracks_get_strips_first_in_ingest_order_before_any_lane() -> None:
    """[if] ingest queues strips [then] they run in order before lanes, [else stop]."""
    world = World([f"old{i}" for i in range(4)])
    world.strips = {f"old{i}" for i in range(4) if i != 3}
    new = ["n4", "n0", "n3", "n1", "n2"]
    world.present = world.present + new
    drain = world.drain()
    assert drain.queue_strips(new) == new
    for _ in range(50):
        if all(sid in world.strips for sid in new):
            break
        drain.tick()
    else:
        raise AssertionError("new ingest strips never finished")
    assert world.strip_runs[:5] == new
    assert world.lane_runs == []
    _run_to_green(drain)
    assert "old3" in world.strips


@pytest.mark.requirement("LIBM-9689")
def test_queue_strips_skips_tracks_with_a_strip_or_a_mapping() -> None:
    """[if] a strip exists or rekordbox maps [then] queue_strips skips it, [else stop]."""
    world = World(["a", "b", "m"], mapped={"m"})
    world.strips = {"a"}
    drain = world.drain()
    assert drain.queue_strips(["a", "b", "m"]) == ["b"]
    drain.tick()
    assert world.strip_runs == ["b"]


@pytest.mark.requirement("LIBM-9689")
def test_a_deck_bump_still_beats_the_ingest_strip_queue() -> None:
    """[if] a deck bump and ingest queue compete [then] the bump runs first, [else stop]."""
    world = World([f"old{i}" for i in range(4)])
    world.strips = {f"old{i}" for i in range(4) if i != 3}
    new = [f"n{i}" for i in range(5)]
    world.present = world.present + new
    drain = world.drain()
    drain.queue_strips(new)
    drain.bump("old3")
    drain.tick()
    assert world.strip_runs[0] == "old3"


@pytest.mark.requirement("LIBM-9689")
def test_the_ingest_strip_queue_does_not_reorder_lanes() -> None:
    """[if] the ingest strip queue is idle [then] lane order is unchanged, [else stop]."""
    present = [f"t{i}" for i in range(6)]
    world = World(present)
    world.strips = set(present)
    drain = world.drain()
    _run_to_green(drain)
    baseline = list(world.lane_runs)
    world2 = World(present)
    world2.strips = set(present)
    drain2 = world2.drain()
    drain2.queue_strips(["t0"])
    _run_to_green(drain2)
    assert world2.lane_runs == baseline


@pytest.mark.requirement("LIBM-9689")
def test_strip_coverage_route_reads_covered_over_present_and_reaches_one_after_the_drain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] strips fill [then] strip_coverage reaches 1.0 on GET, [else stop]."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from apps.webui.server.rb_vendor_pkg import track_rows
    from apps.webui.server.routes import library as library_routes

    world = World([f"t{i}" for i in range(5)])
    drain = world.drain()

    def fake_present(_request: object) -> list[str]:
        return list(world.present)

    def fake_bulk(ids: list[str]) -> track_rows.PreviewStrips:
        return track_rows.PreviewStrips(
            strips={sid: ("QQ==", 1) if sid in world.strips else None for sid in ids},
            unmapped=frozenset(ids),
        )

    monkeypatch.setattr(library_routes, "_present_ids", fake_present)
    monkeypatch.setattr(library_routes, "bulk_preview_strips", fake_bulk)
    app = FastAPI()
    app.include_router(library_routes.router, prefix="/api/v1")
    client = TestClient(app)
    before = client.get("/api/v1/library/strip-coverage").json()
    assert before["strip_coverage"] == 0.0
    assert before["present"] == 5
    assert before["unmapped_missing"] == 5
    _run_to_green(drain)
    after = client.get("/api/v1/library/strip-coverage").json()
    assert after["strip_coverage"] == 1.0
    assert after["missing"] == 0
    monkeypatch.setattr(library_routes, "_present_ids", lambda _request: [])
    empty_app = FastAPI()
    empty_app.include_router(library_routes.router, prefix="/api/v1")
    empty = TestClient(empty_app).get("/api/v1/library/strip-coverage").json()
    assert empty["strip_coverage"] is None


def test_a_mapped_track_with_no_anlz_preview_gets_a_strip_once_wanted() -> None:
    """[if] a mapped track has no ANLZ preview and row-assets wants it [then] the strip phase writes ours, [else stop]."""
    world = World(["a", "m", "n"], mapped={"m", "n"})
    world.strips = {"a"}
    drain = world.drain()
    drain.tick()
    assert world.strip_runs == [], "control: a mapped track is skipped until wanted"
    drain.want_strips(["m"])
    drain.tick()
    assert world.strip_runs == ["m"]
    assert "n" not in world.strips, "a mapped track nobody wanted still gets no strip"


def test_row_assets_bumps_and_reports_a_mapped_row_with_no_preview_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a mapped row has no preview strip [then] row-assets bumps it and lists it pending, [else stop]."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from apps.webui.server import deps
    from apps.webui.server.routes import library as library_routes

    world = World(["m", "u", "s"], mapped={"m", "s"})
    drain = world.drain()

    class Backend:
        def get_tracks_bulk(self, ids: list[str]) -> dict[str, str]:
            return {sid: sid for sid in ids}

    def fake_rows(tracks: list[str], **_kw: object) -> list[dict[str, object]]:
        return [
            {
                "stable_id": sid,
                "preview_b64": "QQ==" if sid == "s" else None,
                "preview_max": 1 if sid == "s" else None,
                "has_rb_mapping": sid in world.mapped,
                "vocals": {"status": "not_analyzed"},
                "artwork_available": False,
                "artwork_status": "no_image_path",
                "stems": {},
                "tempo_curve": None,
            }
            for sid in tracks
        ]

    monkeypatch.setattr(library_routes.rb_vendor, "build_track_rows", fake_rows)
    app = FastAPI()
    app.include_router(library_routes.router, prefix="/api/v1")
    app.state.ahead_analysis = drain
    app.dependency_overrides[deps.get_read_state] = Backend
    app.dependency_overrides[deps.get_library_data_dir] = lambda: Path("/nonexistent")
    app.dependency_overrides[deps.get_library_state_db] = lambda: Path("/nonexistent/state.db")
    answer = TestClient(app).post("/api/v1/library/row-assets", json={"ids": ["m", "u", "s"]})
    assert answer.status_code == 200, answer.text
    assert answer.json()["pending"] == ["m", "u"]
    drain.tick()
    assert set(world.strip_runs) == {"m", "u"}


def test_row_assets_neither_lists_nor_bumps_a_failed_strip(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] row-assets lists or bumps an id whose strip decode failed (#9571) [then] fail, [else stop]."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from apps.webui.server import deps
    from apps.webui.server.routes import library as library_routes

    world, drain = _world_with_a_failed_strip()
    drain.retry_failed_for(["b"])
    world.write_strip = World.write_strip.__get__(world)  # type: ignore[method-assign]

    class Backend:
        def get_tracks_bulk(self, ids: list[str]) -> dict[str, str]:
            return {sid: sid for sid in ids}

    def fake_rows(tracks: list[str], **_kw: object) -> list[dict[str, object]]:
        return [
            {
                "stable_id": sid, "preview_b64": None, "preview_max": None, "has_rb_mapping": False,
                "vocals": {"status": "not_analyzed"}, "artwork_available": False,
                "artwork_status": "no_image_path", "stems": {}, "tempo_curve": None,
            }
            for sid in tracks
        ]

    monkeypatch.setattr(library_routes.rb_vendor, "build_track_rows", fake_rows)
    app = FastAPI()
    app.include_router(library_routes.router, prefix="/api/v1")
    app.state.ahead_analysis = drain
    app.dependency_overrides[deps.get_read_state] = Backend
    app.dependency_overrides[deps.get_library_data_dir] = lambda: Path("/nonexistent")
    app.dependency_overrides[deps.get_library_state_db] = lambda: Path("/nonexistent/state.db")
    answer = TestClient(app).post("/api/v1/library/row-assets", json={"ids": ["a", "b"]})
    assert answer.status_code == 200, answer.text
    assert answer.json()["pending"] == ["b"], "a failed strip waits for POST /ahead-analysis/retry"
    world.strip_runs.clear()
    drain.tick()
    assert world.strip_runs == ["b"]


def test_retry_tells_open_lists_which_failed_strips_to_ask_for_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] POST retry re-arms failed strips and no row refresh names them [then] rows in view stay blank, [else stop]."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from apps.webui.server.routes import ahead_analysis as routes

    _world, drain = _world_with_a_failed_strip()
    events: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(routes, "publish", lambda name, payload: events.append((name, payload)))
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.state.ahead_analysis = drain
    client = TestClient(app)
    assert client.post("/api/v1/ahead-analysis/retry").json() == {"ok": True}
    assert events == [("library.changed", {"kind": "library_jobs", "ids": ["a", "b"]})]
    assert client.post("/api/v1/ahead-analysis/retry").json() == {"ok": True}
    assert len(events) == 1, "nothing was failed, so no row is asked for again"
