"""Every engine death reaches the error sink with its signal and top frames.

Wed 18 Nov 2026: the engine died mid-set with SIGBUS inside libsndfile, and a second time was killed for not
answering health. The shell wrote both to the local crash list, but nothing reached the error sink the hourly
triage reads, and the Python frames of the fault sat only in the faulthandler log. The next engine to start now
copies every engine death the shell recorded into the sink, once, with the frames the dead engine's faulthandler
wrote.

[if] an engine dies [then] the next engine writes one sink event with its signal and frames, [else stop].
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from apps.shared import crash_log
from apps.shared.telemetry import sink

pytestmark = pytest.mark.requirement("CRASH-16283")

#: A child that arms faulthandler like the engine does and faults in a named function on a worker thread.
_FAULTING_CHILD = """
import faulthandler, signal, sys, threading
faulthandler.enable(file=open(sys.argv[1], "a", encoding="utf-8"), all_threads=True)
def open_the_track_file():
    faulthandler._sigsegv()
thread = threading.Thread(target=open_the_track_file)
thread.start()
thread.join()
"""


def _shell_record(data_dir: Path, crash_id: str, kind: str, reason: str, detail: str) -> None:
    logs = data_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    record = {
        "schema": 1,
        "id": crash_id,
        "at": "2026-11-18T18:18:00.876Z",
        "source": "shell",
        "kind": kind,
        "reason": reason,
        "detail": detail,
        "build": None,
        "mode": "performance",
        "log_tail": [],
    }
    with (logs / "crashes.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps(record) + "\n")


def _sink_lines(path: Path) -> list[dict[str, str]]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@pytest.fixture()
def sink_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "sink.jsonl"
    monkeypatch.setenv(sink.ERROR_SINK_ENV, str(path))
    sink.reset_rate_state_for_tests()
    return path


def test_a_native_fault_reaches_the_sink_with_the_signal_and_the_faulting_frame(
    tmp_path: Path, sink_file: Path
) -> None:
    """[if] the engine died on a native fault [then] the next engine writes one sink event naming the signal and
    the function that faulted, else stop."""
    data_dir = tmp_path / "data"
    (data_dir / "logs").mkdir(parents=True)
    fault_log = data_dir / crash_log.FAULTHANDLER_LOG_NAME
    child = subprocess.run([sys.executable, "-c", _FAULTING_CHILD, str(fault_log)], check=False, capture_output=True)
    assert child.returncode != 0, "if the child did not die then there is no real fault trace to read"
    _shell_record(data_dir, "c1", "engine-exit", "exit code -1", "engine-exited(signal SIGSEGV)")

    assert crash_log.sink_engine_deaths(data_dir) == 1
    (event,) = _sink_lines(sink_file)
    assert event["kind"] == "engine" and event["source_site"] == "engine-death:engine-exit"
    assert "SIGSEGV" in event["message"], (
        f"if the signal is missing then triage cannot tell a fault from a kill: {event}"
    )
    assert "open_the_track_file" in event["message"], f"if the frame is missing then nobody knows what crashed: {event}"
    assert "Segmentation fault" in event["message"]


def test_each_death_is_sunk_once(tmp_path: Path, sink_file: Path) -> None:
    """[if] the engine starts again with no new death [then] nothing more reaches the sink, else stop."""
    data_dir = tmp_path / "data"
    _shell_record(data_dir, "c1", "engine-hang", "it stopped answering health checks", "")
    assert crash_log.sink_engine_deaths(data_dir) == 1
    assert crash_log.sink_engine_deaths(data_dir) == 0, "if a death is sunk on every boot then triage counts ghosts"
    _shell_record(data_dir, "c2", "engine-exit", "exit code -1", "engine-exited(signal SIGBUS)")
    assert crash_log.sink_engine_deaths(data_dir) == 1
    events = _sink_lines(sink_file)
    assert [e["source_site"] for e in events] == ["engine-death:engine-hang", "engine-death:engine-exit"]
    assert "no fault trace" in events[0]["message"], "if a hang claims frames then they belong to another death"


def test_other_crashes_and_an_empty_list_sink_nothing(tmp_path: Path, sink_file: Path) -> None:
    """[if] the list holds only renderer or engine-exception records, or does not exist [then] no death is sunk,
    else stop."""
    data_dir = tmp_path / "data"
    assert crash_log.sink_engine_deaths(data_dir) == 0
    _shell_record(data_dir, "r1", "renderer-gone", "crashed", "")
    assert crash_log.sink_engine_deaths(data_dir) == 0
    assert _sink_lines(sink_file) == []
