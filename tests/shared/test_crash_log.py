"""CRASH-16130: the local crash list and the engine's crash hooks.

[if] a crash is recorded or read [then] the list holds it with build, mode and log tail, newest first, [else stop].
"""

from __future__ import annotations

import json
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest

from apps.shared import crash_log

pytestmark = pytest.mark.requirement("CRASH-16130")


def _data_dir(tmp_path: Path) -> Path:
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "engine.log").write_text("\n".join(f"engine {i}" for i in range(60)) + "\n")
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "ui-prefs.json").write_text(json.dumps({"app_mode": {"id": "performance"}}))
    return tmp_path


def test_a_record_carries_build_mode_and_log_tail(tmp_path: Path) -> None:
    """[if] a crash is built [then] it names kind, time, build, mode and the last 40 engine log lines, [else stop]."""
    paths = crash_log.CrashPaths(_data_dir(tmp_path))
    record = crash_log.build_crash_record(
        paths,
        kind="engine-exception",
        reason="ValueError: x",
        detail="tb",
        build={"git_sha": "abc"},
        now=datetime(2026, 11, 18, 10, 0, tzinfo=UTC),
    )
    assert record["at"] == "2026-11-18T10:00:00.000Z"
    assert record["mode"] == "performance"
    assert record["build"] == {"git_sha": "abc"}
    assert len(record["log_tail"]) == 40 and record["log_tail"][-1] == "engine 59"


def test_read_lists_newest_first_and_tracks_seen(tmp_path: Path) -> None:
    """[if] two crashes are recorded and one is marked seen [then] unseen lists only the other, [else stop]."""
    paths = crash_log.CrashPaths(_data_dir(tmp_path))
    old = crash_log.build_crash_record(
        paths, kind="engine-exit", reason="a", detail="", build=None, now=datetime(2026, 11, 18, 9, tzinfo=UTC)
    )
    new = crash_log.build_crash_record(
        paths, kind="renderer-gone", reason="b", detail="", build=None, now=datetime(2026, 11, 18, 10, tzinfo=UTC)
    )
    crash_log.append_crash(paths, old)
    crash_log.append_crash(paths, new)
    listed = crash_log.read_crashes(paths, unseen_only=False, limit=10)
    assert [c["id"] for c in listed["crashes"]] == [new["id"], old["id"]]
    assert crash_log.mark_seen(paths, [new["id"]]) == 1
    unseen = crash_log.read_crashes(paths, unseen_only=True, limit=10)
    assert unseen["unseen_count"] == 1 and [c["id"] for c in unseen["crashes"]] == [old["id"]]


def test_a_malformed_line_is_counted_not_hidden(tmp_path: Path) -> None:
    """[if] the file holds a broken line [then] the read reports malformed_lines=1, [else stop]."""
    paths = crash_log.CrashPaths(_data_dir(tmp_path))
    paths.crashes.write_text("not json\n")
    assert crash_log.read_crashes(paths, unseen_only=False, limit=10)["malformed_lines"] == 1


def test_engine_hooks_record_main_and_thread_exceptions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] an unhandled exception reaches the engine's hooks [then] it is recorded and the old hook still runs, [else stop]."""
    data_dir = _data_dir(tmp_path)
    called: list[str] = []
    monkeypatch.setattr(sys, "excepthook", lambda *a: called.append("sys"))
    monkeypatch.setattr(threading, "excepthook", lambda a: called.append("thread"))
    monkeypatch.setattr(crash_log.faulthandler, "enable", lambda **kw: None)
    crash_log.install_engine_crash_hooks(data_dir, lambda: {"git_sha": "abc"})
    try:
        raise RuntimeError("boom")
    except RuntimeError as exc:
        sys.excepthook(RuntimeError, exc, exc.__traceback__)
    worker = threading.Thread(target=lambda: (_ for _ in ()).throw(ValueError("in thread")))
    worker.start()
    worker.join()
    kinds = [json.loads(line)["kind"] for line in (data_dir / "logs" / "crashes.jsonl").read_text().splitlines()]
    assert kinds == ["engine-exception", "engine-thread-exception"]
    assert called == ["sys", "thread"]
