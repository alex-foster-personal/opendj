"""A stems worker's own words reach the engine log, bounded and scrubbed.

The alpha.3 acceptance run found 0 mentions of the stems worker in every
data-dir log: the job chassis kept stderr on the job row only, and the library
lane's ``subprocess.run`` left the item's reason as "returned non-zero exit
status 1". Real JobStore, real JobRunner, real forked ``python`` workers.

[if] a failing stems worker leaves no readable, bounded, path-free reason in the log [then] fail, [else stop].

Single-line intent:
  - if a failing job worker leaves no readable reason in the engine log then a
    user's log bundle cannot say why stems failed
  - if a worker's stderr reaches the log unbounded or with a library path then
    the log grows without limit or carries a track's location
  - if a failing library-lane stems worker leaves only an exit status as the
    item's reason then the lane cannot say why

-Claude
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from apps.engine_core.jobs.runner import JobRunner, register_worker, unregister_worker
from apps.engine_core.jobs.store import JobStore
from apps.shared import worker_log

pytestmark = pytest.mark.requirement("STEM-17243")

KIND = "worker-log-test"
TERMINAL = {"succeeded", "failed", "cancelled", "unknown"}
LIBRARY_PATH = "/Users/someone/Music/Secret Artist - Hidden Title.mp3"
FAILING = (
    "import sys\n"
    "print('[stems-local] 0/1 separated', file=sys.stderr, flush=True)\n"
    f"print('error: truncated or corrupt audio in {LIBRARY_PATH}', file=sys.stderr, flush=True)\n"
    "sys.exit(3)\n"
)
CHATTY = "import sys\nfor i in range(5000): print(f'line {i} ' + 'x' * 900, file=sys.stderr)\n"


def _script(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


@pytest.fixture
def store(tmp_path: Path) -> Iterator[JobStore]:
    opened = JobStore(tmp_path / "jobs.db", boot_id="boot-worker-log", owner_pid=os.getpid())
    opened.recover()
    yield opened
    opened.close()
    unregister_worker(KIND)


def _drive(store: JobStore, job_id: str) -> dict[str, Any]:
    async def _go() -> dict[str, Any]:
        runner = JobRunner(store, poll_s=0.05)
        await runner.start()
        try:
            for _ in range(600):
                row = store.get(job_id)
                if row["status"] in TERMINAL:
                    return row
                await asyncio.sleep(0.05)
            raise AssertionError(f"job {job_id} never went terminal")
        finally:
            await runner.stop()

    return asyncio.run(_go())


def _engine_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "apps.engine_core.jobs.runner"]


def test_a_failing_job_worker_leaves_a_readable_reason_in_the_engine_log(
    store: JobStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] a failing job worker's reason is missing from the engine log or carries a path [then] fail, [else stop]."""
    script = _script(tmp_path, "stems_local_worker.py", FAILING)
    register_worker(KIND, lambda _payload: [sys.executable, str(script), "--data-dir", str(tmp_path)])
    caplog.set_level(logging.INFO, logger="apps.engine_core.jobs.runner")

    job = _drive(store, store.enqueue(KIND, {})["id"])

    assert job["status"] == "failed", job
    lines = _engine_lines(caplog)
    text = "\n".join(lines)
    assert f"job {job['id']} {KIND} worker stems_local_worker.py started" in text, text
    assert f"job {job['id']} {KIND} worker stems_local_worker.py exited 3" in text, text
    assert "truncated or corrupt audio" in text, f"if the worker's reason is not in the log then broken: {text}"
    assert "Secret Artist" not in text and "/Users/someone" not in text, text
    assert "<path.mp3>" in text, text
    assert str(tmp_path) not in text, "the argv carries the data dir and must not be logged"
    failed = [r for r in caplog.records if "exited 3" in r.getMessage()]
    assert failed and all(r.levelno == logging.WARNING for r in failed)


def test_a_succeeding_job_worker_logs_its_exit_at_info(
    store: JobStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] a succeeding worker's exit is not logged at INFO [then] fail, [else stop]."""
    script = _script(tmp_path, "ok_worker.py", "import sys; print('[ok] done', file=sys.stderr)\n")
    register_worker(KIND, lambda _payload: [sys.executable, str(script)])
    caplog.set_level(logging.INFO, logger="apps.engine_core.jobs.runner")

    job = _drive(store, store.enqueue(KIND, {})["id"])

    assert job["status"] == "succeeded", job
    exits = [r for r in caplog.records if "ok_worker.py exited 0" in r.getMessage()]
    assert exits and exits[0].levelno == logging.INFO
    assert any("[ok] done" in line for line in _engine_lines(caplog))


def test_worker_stderr_in_the_engine_log_is_bounded(
    store: JobStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] more than 20 stderr lines or a line over 300 chars reach the log [then] fail, [else stop]."""
    script = _script(tmp_path, "chatty.py", CHATTY)
    register_worker(KIND, lambda _payload: [sys.executable, str(script)])
    caplog.set_level(logging.INFO, logger="apps.engine_core.jobs.runner")

    _drive(store, store.enqueue(KIND, {})["id"])

    tail = [line for line in _engine_lines(caplog) if " stderr: " in line]
    assert len(tail) == worker_log.TAIL_LINES, len(tail)
    assert "line 4999 " in tail[-1]
    body = [line.split(" stderr: ", 1)[1] for line in tail]
    assert max(len(b) for b in body) <= worker_log.LINE_CHARS


def test_a_failing_lane_stems_worker_names_its_reason_on_the_item_and_in_the_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] a failing lane worker leaves only an exit status as the item reason [then] fail, [else stop]."""
    from apps.analysis import queue_user as user
    from apps.analysis import queue_user_runner
    from apps.analysis.store import open_conn

    script = _script(tmp_path, "stems_local_worker.py", FAILING)
    monkeypatch.setenv("MUSIC_DJ_LIBRARY_JOBS_RUNNER", "live")
    monkeypatch.setattr("apps.stems.job.build_argv", lambda _payload: [sys.executable, str(script)])
    db = tmp_path / "state.db"
    conn = open_conn(db)
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"\0")
    conn.execute(
        "INSERT INTO tracks (stable_id, stable_id_tier, title, duration_ms, file_path, created_at, updated_at) "
        "VALUES ('a', 'inferred', 'a', 180000, ?, '2026-12-05T00:00:00Z', '2026-12-05T00:00:00Z')",
        (str(audio),),
    )
    conn.commit()
    user.ensure_user_schema(conn)
    user.enqueue_next(
        conn, lane="stems", stable_ids=["a"], placement="next", stems_root=tmp_path / "stems", data_dir=tmp_path
    )
    caplog.set_level(logging.INFO, logger="apps.analysis.queue_user_runner")

    outcome = queue_user_runner.tick_lane(
        conn, "stems", runner_id="t", stems_root=tmp_path / "stems", data_dir=tmp_path
    )

    assert outcome == "ran"
    item = user.list_lane(conn, "stems", include_settled=True)[0]
    conn.close()
    assert item.state == "failed"
    assert item.reason is not None and "truncated or corrupt audio" in item.reason, item.reason
    assert "Secret Artist" not in item.reason, item.reason
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "stems lane a worker stems_local_worker.py exited 3" in text, text
    assert "truncated or corrupt audio" in text and "Secret Artist" not in text, text
