"""LIBM-128: the folder-rescan background scheduler, against a real state.db.

Contract: ``apps/engine_core/setup/folder_rescan_scheduler.py``. No CLI, no
mocked reconcile in the lifecycle tests -- only the backoff and single-flight
tests inject a test-seam ``reconcile_fn`` (the same pattern
``private-path-redacted`` uses for its ``sync_fn``),
because forcing a slow or failing REAL reconcile round deterministically
would need its own filesystem race.

  - [if] no folder import is on record [then] the scheduler never starts
    a round, [else stop].
  - [if] a folder import lands on record after boot [then] the scheduler
    picks it up with no restart, [else stop].
  - [if] a round is slow [then] a second round never starts alongside it,
    [else stop].
  - [if] rounds fail repeatedly [then] the retry delay backs off instead
    of hammering, [else stop].
  - [if] stop is called while a round is in flight [then] it is awaited,
    never abandoned, [else stop].
"""

from __future__ import annotations

import asyncio
import functools
import itertools
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import pytest

from apps.engine_core.setup import detect
from apps.engine_core.setup import folder_rescan_scheduler as fr_scheduler
from apps.engine_core.setup import record as setup_record
from apps.shared.state.ingest.folder_rescan import FolderRescanReport
from tests import waits

_FAST = fr_scheduler.FolderRescanCfg(
    INTERVAL_S=0.2,
    INITIAL_DELAY_S=0.0,
    MAX_BACKOFF_S=0.8,
    BEAT_INTERVAL_S=0.05,
    STOP_TIMEOUT_S=15.0,
)
#: Budget for the scheduler's own pacing, charged only while no round is in
#: flight (see :func:`tests.waits.until_scheduler_idle_budget`). With ``_FAST`` the loop owes the
#: next round within one backoff delay plus a beat, at most 0.85 s.
_DEADLINE_S = 10.0


async def _until(
    scheduler: fr_scheduler.FolderRescanScheduler, predicate: Callable[[], bool], what: str
) -> None:
    await waits.until_scheduler_idle_budget(
        (scheduler,), predicate, what, idle_budget_s=_DEADLINE_S
    )


def _mark_folder_import(data_dir: Path, roots: list[str]) -> None:
    setup_record.write(
        data_dir,
        setup_record.SetupRecord(dismissed=True, last_import={"kind": "folder", "roots": roots}),
    )


def _empty_report(signature: str = "sig") -> FolderRescanReport:
    return FolderRescanReport(signature=signature)


# ----- idle / config pickup ----------------------------------------------


def test_idles_with_no_folder_import_on_record(tmp_path: Path) -> None:
    calls: list[object] = []

    def counting_reconcile(writer, roots, previous_signature):
        calls.append(roots)
        return _empty_report()

    async def scenario() -> int:
        scheduler = fr_scheduler.FolderRescanScheduler(
            tmp_path, cfg=_FAST, reconcile_fn=counting_reconcile
        )
        await scheduler.start()
        try:
            await asyncio.sleep(10 * _FAST.BEAT_INTERVAL_S)
        finally:
            await scheduler.stop()
        return scheduler.rounds_started

    rounds_started = asyncio.run(scenario())

    assert rounds_started == 0
    assert calls == []


def test_a_rekordbox_only_import_does_not_start_rounds(tmp_path: Path) -> None:
    """Idle is scoped to ``kind == "folder"`` -- a rekordbox import is a
    different ingest path this scheduler does not own."""
    setup_record.write(
        tmp_path,
        setup_record.SetupRecord(dismissed=True, last_import={"kind": "rekordbox"}),
    )
    calls: list[object] = []

    def counting_reconcile(writer, roots, previous_signature):
        calls.append(roots)
        return _empty_report()

    async def scenario() -> int:
        scheduler = fr_scheduler.FolderRescanScheduler(
            tmp_path, cfg=_FAST, reconcile_fn=counting_reconcile
        )
        await scheduler.start()
        try:
            await asyncio.sleep(10 * _FAST.BEAT_INTERVAL_S)
        finally:
            await scheduler.stop()
        return scheduler.rounds_started

    assert asyncio.run(scenario()) == 0
    assert calls == []


def test_saved_watch_roots_survive_a_later_rekordbox_import(tmp_path: Path) -> None:
    setup_record.write(
        tmp_path,
        setup_record.SetupRecord(
            dismissed=True,
            last_import={"kind": "rekordbox"},
            folder_watch_roots=["/first", "/second"],
        ),
    )
    scheduler = fr_scheduler.FolderRescanScheduler(tmp_path, cfg=_FAST)

    assert scheduler._roots() == [Path("/first"), Path("/second")]


def test_state_db_open_failure_is_a_retryable_round_failure(tmp_path: Path) -> None:
    _mark_folder_import(tmp_path, [str(tmp_path / "music")])
    scheduler = fr_scheduler.FolderRescanScheduler(tmp_path, cfg=_FAST)

    with mock.patch.object(fr_scheduler.state_db, "open_rw", side_effect=OSError("busy")):
        outcome = scheduler.run_round([tmp_path / "music"])

    assert outcome == "error"
    assert scheduler.consecutive_failures == 1
    assert scheduler.rounds_completed == 1


def test_database_locked_round_is_deferred_not_logged_as_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] peer holds writer lock [then] defer round not ERROR log, [else stop]."""
    music = tmp_path / "music"
    music.mkdir()
    _mark_folder_import(tmp_path, [str(music)])
    state_path = tmp_path / "state" / detect.STATE_DB_NAME
    fr_scheduler.state_db.open_rw(state_path).close()
    monkeypatch.setattr(
        fr_scheduler.state_db,
        "open_rw",
        functools.partial(fr_scheduler.state_db.open_rw, busy_timeout_s=0.2),
    )
    holder = sqlite3.connect(str(state_path), isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute("UPDATE schema_meta SET applied_at = applied_at WHERE version = 1")
    scheduler = fr_scheduler.FolderRescanScheduler(tmp_path, cfg=_FAST)
    try:
        with caplog.at_level(logging.INFO):
            outcome = scheduler.run_round([music])
        assert outcome == "error"
        assert scheduler.consecutive_failures == 1
        assert "folder-rescan round deferred" in caplog.text
        assert "folder-rescan round failed" not in caplog.text
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert scheduler.run_round([music]) == "ok"
    assert scheduler.consecutive_failures == 0


def test_folder_import_landing_after_boot_is_picked_up_without_restart(tmp_path: Path) -> None:
    seen_roots: list[list[Path]] = []

    def recording_reconcile(writer, roots, previous_signature):
        seen_roots.append(roots)
        return _empty_report()

    async def scenario() -> None:
        scheduler = fr_scheduler.FolderRescanScheduler(
            tmp_path, cfg=_FAST, reconcile_fn=recording_reconcile
        )
        await scheduler.start()
        try:
            await asyncio.sleep(5 * _FAST.BEAT_INTERVAL_S)
            assert scheduler.rounds_started == 0
            _mark_folder_import(tmp_path, ["/music/root"])
            await _until(
                scheduler, lambda: scheduler.rounds_started >= 1, "a round after config appeared"
            )
        finally:
            await scheduler.stop()

    asyncio.run(scenario())

    assert seen_roots and seen_roots[0] == [Path("/music/root")]


# ----- single flight -------------------------------------------------------


def test_a_slow_round_never_overlaps_another(tmp_path: Path) -> None:
    _mark_folder_import(tmp_path, [str(tmp_path / "music")])
    first_entered, release_first = threading.Event(), threading.Event()
    guard = threading.Lock()
    active = {"now": 0, "max": 0, "calls": 0}

    def gated_reconcile(writer, roots, previous_signature):
        with guard:
            active["now"] += 1
            active["calls"] += 1
            active["max"] = max(active["max"], active["now"])
            first_call = active["calls"] == 1
        try:
            if first_call:
                first_entered.set()
                assert release_first.wait(timeout=_DEADLINE_S), "test never released round 1"
            return _empty_report(signature=f"sig-{active['calls']}")
        finally:
            with guard:
                active["now"] -= 1

    async def scenario() -> None:
        scheduler = fr_scheduler.FolderRescanScheduler(
            tmp_path, cfg=_FAST, reconcile_fn=gated_reconcile
        )
        await scheduler.start()
        try:
            await _until(scheduler, first_entered.is_set, "round 1 to enter reconcile")
            await asyncio.sleep(10 * _FAST.BEAT_INTERVAL_S + 2 * _FAST.INTERVAL_S)
            release_first.set()
            await _until(
                scheduler, lambda: scheduler.rounds_completed >= 3, "three completed rounds"
            )
        finally:
            release_first.set()
            await scheduler.stop()

    asyncio.run(scenario())

    assert active["max"] == 1


# ----- backoff ---------------------------------------------------------------


def test_failing_rounds_back_off(tmp_path: Path) -> None:
    _mark_folder_import(tmp_path, [str(tmp_path / "music")])
    starts: list[float] = []

    def failing_reconcile(writer, roots, previous_signature):
        starts.append(time.monotonic())
        raise RuntimeError("simulated reconcile failure")

    async def scenario() -> int:
        scheduler = fr_scheduler.FolderRescanScheduler(
            tmp_path, cfg=_FAST, reconcile_fn=failing_reconcile
        )
        await scheduler.start()
        try:
            await _until(scheduler, lambda: len(starts) >= 3, "three failed rounds")
        finally:
            await scheduler.stop()
        return scheduler.consecutive_failures

    failures = asyncio.run(scenario())

    assert failures >= 3
    gaps = [later - earlier for earlier, later in itertools.pairwise(starts)]
    assert gaps[0] >= 2 * _FAST.INTERVAL_S
    assert gaps[1] >= 4 * _FAST.INTERVAL_S


def test_a_success_after_failures_resets_the_backoff(tmp_path: Path) -> None:
    _mark_folder_import(tmp_path, [str(tmp_path / "music")])
    state = {"calls": 0}

    def flaky_reconcile(writer, roots, previous_signature):
        state["calls"] += 1
        if state["calls"] <= 2:
            raise RuntimeError("simulated reconcile failure")
        return _empty_report()

    async def scenario() -> int:
        scheduler = fr_scheduler.FolderRescanScheduler(
            tmp_path, cfg=_FAST, reconcile_fn=flaky_reconcile
        )
        await scheduler.start()
        try:
            await _until(scheduler, lambda: scheduler.rounds_completed >= 3, "recovery round")
        finally:
            await scheduler.stop()
        return scheduler.consecutive_failures

    failures_after_recovery = asyncio.run(scenario())

    assert failures_after_recovery == 0


# ----- lifecycle / drain -----------------------------------------------------


def test_stop_awaits_an_in_flight_round_rather_than_abandoning_it(tmp_path: Path) -> None:
    _mark_folder_import(tmp_path, [str(tmp_path / "music")])
    entered, may_finish = threading.Event(), threading.Event()

    def slow_reconcile(writer, roots, previous_signature):
        entered.set()
        assert may_finish.wait(timeout=_DEADLINE_S), "test never released the round"
        return _empty_report()

    finished = {"value": False}

    async def scenario() -> None:
        scheduler = fr_scheduler.FolderRescanScheduler(
            tmp_path, cfg=_FAST, reconcile_fn=slow_reconcile
        )
        await scheduler.start()
        await _until(scheduler, entered.is_set, "the round to enter reconcile")

        async def do_stop() -> None:
            await scheduler.stop()
            finished["value"] = True

        stop_task = asyncio.create_task(do_stop())
        await asyncio.sleep(0.1)
        assert finished["value"] is False, "stop must wait, not abandon, the in-flight round"
        may_finish.set()
        await stop_task

    asyncio.run(scenario())

    assert finished["value"] is True


def test_lifespan_starts_and_stops_cleanly(tmp_path: Path) -> None:
    async def scenario() -> tuple[bool, bool]:
        async with fr_scheduler.folder_rescan_lifespan(tmp_path) as scheduler:
            running_inside = scheduler.running
        return running_inside, scheduler.running

    running_inside, running_after = asyncio.run(scenario())

    assert running_inside is True
    assert running_after is False


def test_status_reports_the_last_report_after_a_real_round(tmp_path: Path) -> None:
    """Real reconcile, real (empty) state.db, real folder: proves ``run_round``
    wires ``reconcile_fn`` -> ``state_db.open_rw`` -> ``.status()`` end to end."""
    root = tmp_path / "music"
    root.mkdir()
    _mark_folder_import(tmp_path, [str(root)])

    scheduler = fr_scheduler.FolderRescanScheduler(tmp_path, cfg=_FAST)
    outcome = scheduler.run_round([root])

    assert outcome == "ok"
    status = scheduler.status()
    assert status["warning"] is None
    assert status["last_cycle_at"] is not None
    assert status["tracks_added_last_cycle"] == 0
    assert (tmp_path / "state" / "state.db").exists()


def test_a_denied_root_warning_is_logged_not_just_recorded(tmp_path: Path, caplog) -> None:
    """AC: 'fails loudly, never silently'. A field on ``report.warning`` that
    nobody polls is silent in practice, so ``run_round`` must also emit a log
    line -- the channel that reaches a process's own logs/alerting without
    requiring a caller to poll ``/setup/status`` first."""
    root = tmp_path / "music"
    _mark_folder_import(tmp_path, [str(root)])

    def denied_reconcile(writer, roots, previous_signature):
        return FolderRescanReport(signature="sig", warning="could not read /music/root: denied")

    scheduler = fr_scheduler.FolderRescanScheduler(
        tmp_path, cfg=_FAST, reconcile_fn=denied_reconcile
    )
    with caplog.at_level("WARNING", logger=fr_scheduler.log.name):
        outcome = scheduler.run_round([root])

    assert outcome == "ok"
    assert any("could not read /music/root: denied" in record.message for record in caplog.records)


def test_a_malformed_setup_record_idles_rather_than_crashing_the_loop(tmp_path: Path) -> None:
    (tmp_path / "setup.json").write_text("not json", encoding="utf-8")

    async def scenario() -> int:
        scheduler = fr_scheduler.FolderRescanScheduler(tmp_path, cfg=_FAST)
        await scheduler.start()
        try:
            await asyncio.sleep(10 * _FAST.BEAT_INTERVAL_S)
        finally:
            await scheduler.stop()
        return scheduler.rounds_started

    assert asyncio.run(scenario()) == 0


# ----- Settings > watched folders (FWATCH-01, LIBM-129) -------------------


def _write_ui_prefs(data_dir: Path, payload: object) -> None:
    import json

    state = data_dir / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / fr_scheduler.UI_PREFS_FILENAME).write_text(json.dumps(payload), encoding="utf-8")


def test_ui_prefs_filename_matches_the_route_that_writes_it() -> None:
    from apps.webui.server.routes import ui_prefs

    assert fr_scheduler.UI_PREFS_FILENAME == ui_prefs._FILENAME


def test_settings_watched_folders_are_watched_with_no_folder_import(tmp_path: Path) -> None:
    """[if] Settings lists a folder on a rekordbox-only setup [then] it is a root."""
    setup_record.write(tmp_path, setup_record.SetupRecord(dismissed=True, last_import={"kind": "rekordbox"}))
    _write_ui_prefs(tmp_path, {"library_watcher_folders": ["/watched/a", "/watched/b"]})
    scheduler = fr_scheduler.FolderRescanScheduler(tmp_path, cfg=_FAST)

    assert scheduler._roots() == [Path("/watched/a"), Path("/watched/b")]


def test_settings_folders_join_setup_roots_without_duplicates(tmp_path: Path) -> None:
    _mark_folder_import(tmp_path, ["/music", "/shared"])
    _write_ui_prefs(tmp_path, {"library_watcher_folders": ["/shared", "/extra"]})
    scheduler = fr_scheduler.FolderRescanScheduler(tmp_path, cfg=_FAST)

    assert scheduler._roots() == [Path("/music"), Path("/shared"), Path("/extra")]


def test_no_prefs_file_leaves_the_setup_roots_alone(tmp_path: Path) -> None:
    _mark_folder_import(tmp_path, ["/music"])
    scheduler = fr_scheduler.FolderRescanScheduler(tmp_path, cfg=_FAST)

    assert scheduler._roots() == [Path("/music")]


def test_malformed_watched_folders_are_logged_and_setup_roots_still_watched(tmp_path: Path, caplog) -> None:
    _mark_folder_import(tmp_path, ["/music"])
    _write_ui_prefs(tmp_path, {"library_watcher_folders": "/not-a-list"})
    scheduler = fr_scheduler.FolderRescanScheduler(tmp_path, cfg=_FAST)

    with caplog.at_level("ERROR"):
        assert scheduler._roots() == [Path("/music")]
    assert "library_watcher_folders is not a list" in caplog.text


def test_a_folder_added_in_settings_after_boot_starts_rounds(tmp_path: Path) -> None:
    """[if] the user adds a watched folder while idle [then] rounds start, no restart."""
    seen: list[list[Path]] = []

    def counting_reconcile(writer, roots, previous_signature):
        seen.append(list(roots))
        return _empty_report()

    music = tmp_path / "music"
    music.mkdir()

    async def scenario() -> None:
        scheduler = fr_scheduler.FolderRescanScheduler(tmp_path, cfg=_FAST, reconcile_fn=counting_reconcile)
        await scheduler.start()
        try:
            await asyncio.sleep(4 * _FAST.BEAT_INTERVAL_S)
            assert scheduler.rounds_started == 0
            _write_ui_prefs(tmp_path, {"library_watcher_folders": [str(music)]})
            await _until(scheduler, lambda: scheduler.rounds_started >= 1, "first round")
        finally:
            await scheduler.stop()

    asyncio.run(scenario())
    assert seen and seen[0] == [music]


def test_a_relative_watched_folder_is_skipped_and_logged(tmp_path: Path, caplog) -> None:
    _write_ui_prefs(tmp_path, {"library_watcher_folders": ["relative/music", "/abs/music"]})
    scheduler = fr_scheduler.FolderRescanScheduler(tmp_path, cfg=_FAST)

    with caplog.at_level("ERROR"):
        assert scheduler._roots() == [Path("/abs/music")]
    assert "non-absolute" in caplog.text
