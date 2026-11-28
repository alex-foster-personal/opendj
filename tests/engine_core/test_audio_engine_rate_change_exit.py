"""The supervisor names a device sample rate change when odj-audio exits.

A stand-in engine speaks the protocol v1 hello, writes the stderr line under
test and exits, so the classification runs through a real child process, real
pipes and a real exit code. Its later runs stay up until stdin closes.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from apps.engine_core.audio_engine import BIN_ENV, AudioEngineSupervisor

RATE_CHANGE_LINE = "stream error: Device sample rate changed"

STAND_IN = f"""#!{sys.executable}
import json, os, sys
runs = os.environ["FAKE_RUNS"]
with open(runs, "a") as f:
    f.write("run\\n")
with open(runs) as f:
    run = len(f.read().splitlines())
hello = {{"type": "hello", "protocol": 1, "engine": "fake", "clock": sys.argv[3],
          "sample_rate": 48000, "ws": "ws://127.0.0.1:9/api/v1/ws"}}
print(json.dumps(hello), flush=True)
if run <= int(os.environ["FAKE_FAILING_RUNS"]):
    sys.stderr.write(os.environ["FAKE_STDERR"] + "\\n")
    sys.stderr.flush()
    sys.exit(7)
for _ in sys.stdin:
    pass
sys.exit(0)
"""

STAND_IN_PYTHON: str = getattr(sys, "_base_executable", None) or sys.executable


def _popen_stand_in(argv: Sequence[str], **kw: Any) -> subprocess.Popen[str]:
    return subprocess.Popen([STAND_IN_PYTHON, *argv], **kw)


def _wait_for(pred: Callable[[], bool], timeout_s: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if pred():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


@pytest.fixture
def make_supervisor(tmp_path: Path) -> Iterator[Callable[..., AudioEngineSupervisor]]:
    made: list[AudioEngineSupervisor] = []
    engine = tmp_path / "odj-audio"
    engine.write_text(STAND_IN, encoding="utf-8")
    engine.chmod(engine.stat().st_mode | stat.S_IXUSR)

    def make(stderr_line: str, failing_runs: int, **kw: Any) -> AudioEngineSupervisor:
        environ = {
            **os.environ,
            BIN_ENV: str(engine),
            "FAKE_RUNS": str(tmp_path / "runs.txt"),
            "FAKE_FAILING_RUNS": str(failing_runs),
            "FAKE_STDERR": stderr_line,
        }
        kw.setdefault("stop_timeout_s", 1.0)
        if os.name == "nt":
            kw.setdefault("popen", _popen_stand_in)
        sup = AudioEngineSupervisor(environ=environ, repo_root=tmp_path, **kw)
        made.append(sup)
        return sup

    yield make
    for sup in made:
        sup.stop()


@pytest.mark.requirement("NAE-15449")
def test_the_rate_change_error_says_audio_restarted(
    make_supervisor: Callable[..., AudioEngineSupervisor],
) -> None:
    """[if] odj-audio exits on a rate change and restarts [then] error says the output device changed its sample rate and audio restarted, [else stop]."""
    sup = make_supervisor(RATE_CHANGE_LINE, failing_runs=1, backoff_s=(5.0,))
    sup.start("wall")
    _wait_for(lambda: sup.status()["state"] == "restarting")
    st = sup.status()

    assert st["exit_cause"] == "device_sample_rate_changed"
    assert st["error"] == (
        "the output device changed its sample rate; odj-audio exited with code 7 and audio restarted"
    )
    assert RATE_CHANGE_LINE in st["stderr_tail"]


@pytest.mark.requirement("NAE-15449")
def test_any_other_exit_keeps_the_plain_code_error(
    make_supervisor: Callable[..., AudioEngineSupervisor],
) -> None:
    """[if] odj-audio exits with any other stderr [then] exit_cause is null and error names only the exit code, [else stop]."""
    sup = make_supervisor("thread 'main' panicked at src/main.rs", failing_runs=1, backoff_s=(5.0,))
    sup.start("wall")
    _wait_for(lambda: sup.status()["state"] == "restarting")
    st = sup.status()

    assert st["exit_cause"] is None
    assert st["error"] == "odj-audio exited with code 7"


@pytest.mark.requirement("NAE-15449")
def test_the_next_good_start_clears_the_cause(
    make_supervisor: Callable[..., AudioEngineSupervisor],
) -> None:
    """[if] the start after a rate change exit succeeds [then] exit_cause is cleared, [else stop]."""
    sup = make_supervisor(RATE_CHANGE_LINE, failing_runs=1, backoff_s=(0.01,))
    sup.start("wall")
    _wait_for(lambda: sup.status()["generation"] == 2 and sup.status()["state"] == "running")
    st = sup.status()

    assert st["restarts"] == 1
    assert st["exit_cause"] is None
    assert st["error"] is None
