"""What differs when the odj-audio supervisor runs on Windows.

The tests that can run on every OS do; the two that are about a Windows
mechanism (a console window, a Job Object) say so in their skip reason
rather than pass where nothing was measured.

Regression lines:
- if the engine's lines are decoded with the machine's code page then broken:
  a refusal naming a track outside that code page stops the supervisor
  reading, and every command after it times out
- if a process with no console starts the engine and a window opens then
  broken: the desktop app would show a console beside itself on every start
- if the supervising process is killed and an engine that is not reading
  stdin is still running then broken: it keeps the output device
- if the engine cannot be tied to this process and is left running then
  broken: that is the orphan the binding exists to rule out
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import psutil
import pytest

from apps.engine_core import audio_engine_win
from apps.engine_core.audio_engine import BIN_ENV, AudioEngineError, AudioEngineSupervisor
from apps.shared import platform_paths
from tests.engine_core.test_audio_engine import (
    STAND_IN_PYTHON,
    _fake_engine,
    _spawns,
    _wait_for,
    make_supervisor,  # noqa: F401 -- the fixture, used by name below
    pid_is_running,
    popen_stand_in,
)

#: ``subprocess.DETACHED_PROCESS``, which the module defines on Windows only:
#: the child gets no console at all, as the desktop shell starts the engine.
DETACHED_PROCESS = 0x00000008

#: A supervisor in a process of its own, so that process can be given no
#: console, or be killed outright. It writes the running status to SUP_OUT
#: (with whether it has a console window itself), then stops the engine or
#: waits to be killed. Started with the interpreter itself, not a venv
#: launcher: a launcher keeps its interpreter in a job of its own, which
#: would end the engine too and hide whether the supervisor's binding does.
SUPERVISOR_PROCESS = """
import json, os, subprocess, sys, time
from pathlib import Path
from apps.engine_core.audio_engine import AudioEngineSupervisor

def popen_stand_in(argv, **kw):
    return subprocess.Popen([sys.executable, *argv], **kw)

kw = {"popen": popen_stand_in} if os.name == "nt" and os.environ["SUP_ENGINE"] == "stand-in" else {}
sup = AudioEngineSupervisor(environ=dict(os.environ), repo_root=Path(os.environ["SUP_ROOT"]), **kw)
sup.start("wall")
deadline = time.monotonic() + 30
while sup.status()["state"] == "starting" and time.monotonic() < deadline:
    time.sleep(0.02)
status = sup.status()
status["supervisor_console_window"] = None
if os.name == "nt":
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetConsoleWindow.restype = ctypes.c_void_p
    status["supervisor_console_window"] = bool(kernel32.GetConsoleWindow())
out = Path(os.environ["SUP_OUT"])
out.with_suffix(".tmp").write_text(json.dumps(status), encoding="utf-8")
out.with_suffix(".tmp").replace(out)
if os.environ["SUP_THEN"] == "stop":
    sup.stop()
    raise SystemExit(0)
time.sleep(300)
"""


def supervisor_process(
    tmp_path: Path, environ: Mapping[str, str], *, engine: str, then: str, creationflags: int = 0
) -> tuple[subprocess.Popen[bytes], dict[str, Any]]:
    """Start ``SUPERVISOR_PROCESS`` and return it with the status it wrote."""
    out = tmp_path / "supervisor-status.json"
    env = {
        **environ,
        "PYTHONPATH": str(platform_paths.PROJECT_ROOT),
        "SUP_ROOT": str(tmp_path),
        "SUP_OUT": str(out),
        "SUP_ENGINE": engine,
        "SUP_THEN": then,
    }
    with (tmp_path / "supervisor-stderr.txt").open("wb") as stderr:
        proc = subprocess.Popen(
            [STAND_IN_PYTHON, "-c", SUPERVISOR_PROCESS],
            env=env,
            cwd=str(platform_paths.PROJECT_ROOT),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr,
            creationflags=creationflags,
        )
    try:
        _wait_for(lambda: out.exists() or proc.poll() is not None, timeout_s=60.0)
        assert out.exists(), (tmp_path / "supervisor-stderr.txt").read_text(errors="replace")
    except BaseException:
        proc.kill()
        raise
    return proc, json.loads(out.read_text(encoding="utf-8"))


def stand_in_environ(tmp_path: Path, mode: str) -> dict[str, str]:
    return {
        **os.environ,
        BIN_ENV: str(_fake_engine(tmp_path)),
        "FAKE_MODE": mode,
        "FAKE_LOG": str(tmp_path / "spawns.jsonl"),
    }


def kill_if_running(pid: int) -> None:
    """End a process a failed test left behind, so it does not sit there."""
    if pid_is_running(pid):
        psutil.Process(pid).kill()


def test_a_reply_in_utf8_arrives_whole_and_the_engine_keeps_answering(
    make_supervisor: Callable[..., AudioEngineSupervisor],  # noqa: F811
) -> None:
    sup = make_supervisor("ok")
    sup.start("wall")
    _wait_for(lambda: sup.status()["state"] == "running")
    # The Cyrillic letter is the bytes D0 9D in UTF-8, and 9D is a byte the
    # Windows-1252 code page does not define: decoding the engine's lines
    # with the machine's code page raised there and ended the reader.
    said = "cannot open D:\\Music\\Ночь é.mp3"
    with pytest.raises(AudioEngineError) as e:
        sup.command({"type": "say", "text": said}, timeout_s=5)
    assert (e.value.code, str(e.value)) == ("io", said)
    # Control: the supervisor is still reading the engine after that line.
    assert sup.command({"type": "play", "deck": 1, "playing": True}, timeout_s=5)["ok"] is True
    assert sup.status()["state"] == "running"
    # Bytes that are not UTF-8 stay where they can be seen, as escapes: they
    # are neither dropped nor the end of the reader.
    _wait_for(lambda: "caf\\xe9 is not utf-8" in sup.status()["stderr_tail"])


@pytest.mark.skipif(os.name != "nt", reason="console windows exist on Windows only")
def test_an_engine_started_by_a_process_with_no_console_opens_no_window(tmp_path: Path) -> None:
    proc, status = supervisor_process(
        tmp_path,
        stand_in_environ(tmp_path, "ok"),
        engine="stand-in",
        then="stop",
        creationflags=DETACHED_PROCESS,
    )
    assert proc.wait(30) == 0
    assert status["state"] == "running", status
    # Control: the supervising process really had no console, which is what
    # makes Windows give a console child a window of its own.
    assert status["supervisor_console_window"] is False
    spawn = _spawns(tmp_path / "spawns.jsonl")[0]
    assert spawn["console_window"] is False, "the engine opened a visible console window"


@pytest.mark.skipif(
    os.name != "nt",
    reason="the Job Object is Windows-only; on POSIX the engine leaves on stdin "
    "end-of-file alone, which a stand-in that ignores it cannot show",
)
def test_an_engine_that_ignores_end_of_file_dies_with_the_supervising_process(
    tmp_path: Path,
) -> None:
    proc, status = supervisor_process(
        tmp_path, stand_in_environ(tmp_path, "ignore_eof"), engine="stand-in", then="wait"
    )
    pid = status["pid"]
    try:
        assert status["state"] == "running", status
        # Control: the stand-in is the process the supervisor reported, and it
        # is alive while its supervisor is.
        assert _spawns(tmp_path / "spawns.jsonl")[0]["pid"] == pid
        assert pid_is_running(pid)
        proc.kill()
        proc.wait(10)
        # It reads end-of-file and then sleeps for a minute: only the kernel
        # ending it gets it out within this bound.
        _wait_for(lambda: not pid_is_running(pid), timeout_s=10.0)
    finally:
        proc.kill()
        kill_if_running(pid)


def test_an_engine_that_cannot_be_tied_to_this_process_is_not_left_running(
    make_supervisor: Callable[..., AudioEngineSupervisor],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(proc: subprocess.Popen[str]) -> None:
        raise OSError("the job would not take it")

    started: list[subprocess.Popen[str]] = []

    def popen(argv: Sequence[str], **kw: Any) -> subprocess.Popen[str]:
        start = popen_stand_in if os.name == "nt" else subprocess.Popen
        started.append(start(argv, **kw))
        return started[-1]

    monkeypatch.setattr(audio_engine_win, "bind_to_this_process", refuse)
    sup = make_supervisor("ok", popen=popen)
    sup.start("wall")
    _wait_for(lambda: sup.status()["state"] == "failed")
    assert "the job would not take it" in sup.status()["error"]
    assert len(started) == 1, "a start that cannot be bound is not retried"
    # Ended and reaped by the supervisor, not left for somebody else.
    assert started[0].poll() is not None
    assert not pid_is_running(started[0].pid)
