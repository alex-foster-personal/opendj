"""Review-thread regressions for PR #1586 / issue #1557.

Single-line intent, one assertion block each:
- if stable_id resolution binds more than SQLite's cap in one IN clause, a
  whole-library enqueue dies before planning -- broken.
- if a second live runner takes over a batch, two pools analyze the same
  tracks -- broken.
- if TrackVanished is terminal failed, restoring the file and resuming never
  retries it -- broken.
"""
from __future__ import annotations

import os
from concurrent.futures import Future
from pathlib import Path

import pytest

from apps.analysis import admission, queue_batch_lease, queue_store
from apps.analysis import queue as queue_api
from apps.analysis.backends.base import TrackVanished
from apps.analysis.queue_runner import RunSummary, _RunContext, _settle_one, run_batch
from apps.analysis.queue_targets import candidates_from_state
from apps.analysis.store import open_conn
from apps.shared import events as shared_events

from .queue_probe_backends import PROBE_DIR_ENV, BeatgridProbeV1


def _candidate(stable_id: str, tmp_path: Path) -> admission.Candidate:
    audio = tmp_path / f"{stable_id}.wav"
    audio.write_bytes(b"\0")
    return admission.Candidate(
        stable_id=stable_id,
        lane="beatgrid",
        backend=BeatgridProbeV1.name,
        file_path=str(audio),
        duration_s=180.0,
    )


def test_candidates_from_state_chunks_past_the_sqlite_bind_limit(
    tmp_path: Path,
) -> None:
    conn = open_conn(tmp_path / "state.db")
    ids = [f"sid_{i}" for i in range(1005)]
    for sid in ids:
        audio = tmp_path / f"{sid}.wav"
        audio.write_bytes(b"\0")
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, title, duration_ms, "
            "file_path, created_at, updated_at) VALUES (?, 'inferred', ?, ?, ?, "
            "'2026-09-11T00:00:00Z', '2026-09-11T00:00:00Z')",
            (sid, sid, 180_000, str(audio)),
        )
    conn.commit()
    out = candidates_from_state(
        conn, ids, lane="beatgrid", backend=BeatgridProbeV1.name
    )
    assert len(out) == len(ids)
    conn.close()


def test_a_live_runner_refuses_a_second_concurrent_drain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "state.db"
    conn = open_conn(db)
    result = queue_api.enqueue(conn, [_candidate("a", tmp_path)])
    conn.execute(
        "UPDATE analysis_queue_batch SET state = ?, active_runner_id = ?, "
        "active_runner_pid = ? WHERE batch_id = ?",
        (
            queue_store.BATCH_RUNNING,
            "runner-a",
            999_999,
            result.batch_id,
        ),
    )
    conn.commit()
    monkeypatch.setattr(
        queue_batch_lease, "pid_is_alive", lambda pid: int(pid) == 999_999
    )
    with pytest.raises(queue_api.QueueError, match="already being drained"):
        run_batch(conn, result.batch_id, backend_cls=BeatgridProbeV1)
    conn.close()


@pytest.mark.requirement("NATIVE-8905")
def test_resume_refuses_while_a_live_runner_pid_is_alive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] resume hits a live runner pid [then] it raises naming that pid, [else stop]."""
    db = tmp_path / "state.db"
    conn = open_conn(db)
    result = queue_api.enqueue(conn, [_candidate("a", tmp_path)])
    batch = queue_store.get_batch(conn, result.batch_id)
    assert batch is not None
    workers_before = batch.workers
    band_before = batch.band
    conn.execute(
        "UPDATE analysis_queue_batch SET state = ?, active_runner_pid = ? "
        "WHERE batch_id = ?",
        (queue_store.BATCH_RUNNING, 999_999, result.batch_id),
    )
    conn.commit()
    monkeypatch.setattr(
        queue_batch_lease, "pid_is_alive", lambda pid: int(pid) == 999_999
    )
    with pytest.raises(queue_api.QueueError) as exc_info:
        queue_api.resume(conn, result.batch_id)
    msg = str(exc_info.value)
    assert "999999" in msg
    assert "drained" in msg or "runner" in msg
    items = queue_store.list_items(conn, result.batch_id)
    assert all(i.state == queue_store.ITEM_PENDING for i in items)
    batch = queue_store.get_batch(conn, result.batch_id)
    assert batch is not None
    assert batch.state == queue_store.BATCH_RUNNING
    assert batch.workers == workers_before
    assert batch.band == band_before
    conn.close()


@pytest.mark.requirement("NATIVE-8905")
def test_resume_refuses_after_cancel_while_the_runner_pid_is_still_alive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] cancel left a live pid [then] resume refuses until that pid exits, [else stop]."""
    db = tmp_path / "state.db"
    conn = open_conn(db)
    result = queue_api.enqueue(conn, [_candidate("a", tmp_path)])
    item = queue_store.claim_next(conn, result.batch_id, runner_id="runner-a")
    assert item is not None
    assert item.state == queue_store.ITEM_RUNNING
    queue_api.cancel(conn, result.batch_id)
    conn.execute(
        "UPDATE analysis_queue_batch SET active_runner_pid = ? WHERE batch_id = ?",
        (999_999, result.batch_id),
    )
    conn.commit()
    monkeypatch.setattr(
        queue_batch_lease, "pid_is_alive", lambda pid: int(pid) == 999_999
    )
    with pytest.raises(queue_api.QueueError) as exc_info:
        queue_api.resume(conn, result.batch_id)
    assert "999999" in str(exc_info.value)
    items = queue_store.list_items(conn, result.batch_id)
    assert all(i.state == queue_store.ITEM_CANCELLED for i in items)
    batch = queue_store.get_batch(conn, result.batch_id)
    assert batch is not None
    assert batch.state == queue_store.BATCH_CANCELLED
    conn.close()


@pytest.mark.requirement("NATIVE-8905")
def test_resume_of_a_dead_runner_pid_still_revives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the runner pid is dead [then] resume revives the abandoned items, [else stop]."""
    db = tmp_path / "state.db"
    conn = open_conn(db)
    result = queue_api.enqueue(conn, [_candidate("a", tmp_path)])
    queue_api.cancel(conn, result.batch_id)
    conn.execute(
        "UPDATE analysis_queue_batch SET active_runner_pid = ? WHERE batch_id = ?",
        (999_999, result.batch_id),
    )
    conn.commit()
    monkeypatch.setattr(queue_batch_lease, "pid_is_alive", lambda _pid: False)
    revived = queue_api.resume(conn, result.batch_id)
    assert revived >= 1
    batch = queue_store.get_batch(conn, result.batch_id)
    assert batch is not None
    assert batch.state == queue_store.BATCH_QUEUED
    conn.close()


@pytest.mark.requirement("NATIVE-8905")
def test_resume_refuses_even_when_the_live_pid_is_this_process(
    tmp_path: Path,
) -> None:
    """[if] resume runs in the draining process [then] it still refuses, [else stop]."""
    db = tmp_path / "state.db"
    conn = open_conn(db)
    result = queue_api.enqueue(conn, [_candidate("a", tmp_path)])
    conn.execute(
        "UPDATE analysis_queue_batch SET state = ?, active_runner_pid = ? "
        "WHERE batch_id = ?",
        (queue_store.BATCH_RUNNING, os.getpid(), result.batch_id),
    )
    conn.commit()
    with pytest.raises(queue_api.QueueError) as exc_info:
        queue_api.resume(conn, result.batch_id)
    assert str(os.getpid()) in str(exc_info.value)
    conn.close()


def test_track_vanished_is_deferred_and_retries_on_resume(
    tmp_path: Path,
) -> None:
    db = tmp_path / "state.db"
    conn = open_conn(db)
    result = queue_api.enqueue(conn, [_candidate("a", tmp_path)])
    item = queue_store.claim_next(conn, result.batch_id, runner_id="runner-a")
    assert item is not None

    class DoneFuture(Future):
        def result(self, timeout=None):
            return (
                item.stable_id,
                None,
                f"{TrackVanished.__name__}: file gone",
            )

    ctx = _RunContext(
        conn=conn,
        batch_id=result.batch_id,
        backend_cls=BeatgridProbeV1,
        backend_name=BeatgridProbeV1.name,
        version=BeatgridProbeV1.version,
        runner_id="runner-a",
        workers=1,
        summary=RunSummary(
            batch_id=result.batch_id, runner_id="runner-a", workers=1
        ),
        on_item=None,
    )
    _settle_one(ctx, DoneFuture(), item)
    assert ctx.summary.deferred == 1
    assert ctx.summary.failed == 0
    counts = queue_store.counts_by_state(conn, result.batch_id)
    assert counts[queue_store.ITEM_DEFERRED] == 1

    revived = queue_api.resume(conn, result.batch_id)
    assert revived == 1
    conn.close()


@pytest.mark.requirement("ANALYSIS-15050")
def test_run_batch_records_committed_without_publishing_when_no_hub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] queue_runner runs with no hub [then] committed is recorded and publish is silent, [else stop]."""
    probe_dir = tmp_path / "probe"
    probe_dir.mkdir()
    monkeypatch.setenv(PROBE_DIR_ENV, str(probe_dir))
    published: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(
        shared_events,
        "publish",
        lambda topic, payload: published.append((topic, payload)),
    )
    shared_events.set_hub(None)
    db = tmp_path / "state.db"
    conn = open_conn(db)
    batch = queue_api.enqueue(conn, [_candidate("a", tmp_path)])
    summary = run_batch(conn, batch.batch_id, backend_cls=BeatgridProbeV1)
    conn.close()
    assert published == []
    assert summary.committed == [{"stable_id": "a", "lane": "beatgrid"}]


@pytest.mark.requirement("ANALYSIS-15050")
def test_run_batch_publishes_when_the_engine_hub_is_registered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] queue_runner commits with a hub [then] analysis.changed publishes in-process, [else stop]."""

    class Hub:
        def __init__(self) -> None:
            self.published: list[tuple[str, dict[str, object]]] = []

        def publish(self, topic: str, payload: dict[str, object]) -> None:
            self.published.append((topic, payload))

    hub = Hub()
    shared_events.set_hub(hub)
    probe_dir = tmp_path / "probe"
    probe_dir.mkdir()
    monkeypatch.setenv(PROBE_DIR_ENV, str(probe_dir))
    db = tmp_path / "state.db"
    conn = open_conn(db)
    batch = queue_api.enqueue(conn, [_candidate("a", tmp_path)])
    run_batch(conn, batch.batch_id, backend_cls=BeatgridProbeV1)
    conn.close()
    shared_events.set_hub(None)
    assert hub.published == [
        ("analysis.changed", {"stable_id": "a", "lane": "beatgrid"}),
    ]
