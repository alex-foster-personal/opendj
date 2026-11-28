"""INSTALL-33: the quit watchdog bounds a wedged engine shutdown.

[if] the quit watchdog does not end a wedged shutdown [then] a quit has no bound, [else stop].

Moved from test_quit_is_bounded.py so each module stays under 600 lines.
"""

from __future__ import annotations

import http.client
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from apps.shared.shutdown_bound import QUIT_DEADLINE_S, REAP_BUDGET_S
from tests.engine_core.quit_bounded_helpers import (
    QUIT_WITHIN_S,
    REPO,
    _alive,
    _free_port,
    _stop,
    posix_sigterm,
)

pytestmark = [
    pytest.mark.requirement("INSTALL-33"),
    pytest.mark.requirement("INSTALL-36"),
]

#: Wedges the shutdown the way an unbounded join does, with a real child
#: process that leads its own session, so a process-group signal misses it,
#: and that IGNORES SIGTERM, so the reap has to wait out its grace and SIGKILL.
#: Ready is printed only after that child is ignoring SIGTERM and this
#: process's SIGTERM handler is installed. The test waits for that line
#: before it sends SIGTERM, so the signal cannot land in the gap and exit
#: the process before the watchdog is armed.
WEDGED_ENGINE = """
import os, signal, subprocess, sys, threading, time
from apps.shared.shutdown_bound import arm_quit_watchdog

child = subprocess.Popen(
    [sys.executable, "-c",
     "import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
     "print('ready', flush=True); time.sleep(600)"],
    start_new_session=True, stdout=subprocess.PIPE,
)
assert child.stdout is not None
child_ready = child.stdout.readline()
if child_ready.strip() != b"ready":
    raise SystemExit(f"child never ignored SIGTERM: {child_ready!r}")
stop = threading.Event()

def on_term(*_):
    arm_quit_watchdog()
    stop.set()

signal.signal(signal.SIGTERM, on_term)
print(f"ready {child.pid}", flush=True)
while True:
    time.sleep(0.05)
    if stop.is_set():
        time.sleep(600)  # the wedged teardown the watchdog has to end
"""


@posix_sigterm
def test_the_watchdog_ends_a_wedged_quit_and_reaps_its_children() -> None:
    proc = subprocess.Popen(
        [sys.executable, "-c", WEDGED_ENGINE],
        cwd=REPO,
        stdout=subprocess.PIPE,
        start_new_session=True,
    )
    assert proc.stdout is not None
    ready = proc.stdout.readline()
    assert ready.startswith(b"ready "), f"the wedge was never established: {ready!r}"
    child_pid = int(ready.split()[1])
    assert psutil.pid_exists(child_pid)
    try:
        started = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=QUIT_WITHIN_S + 5)
        took = time.monotonic() - started
        # Its own deadline, not just the 3 s target: the reap is budgeted
        # inside it, so a child that ignores SIGTERM costs nothing extra.
        assert took < QUIT_DEADLINE_S + 0.2, f"the watchdog took {took:.2f}s, past its {QUIT_DEADLINE_S}s deadline"
        assert took >= QUIT_DEADLINE_S - REAP_BUDGET_S - 0.2, (
            f"exited after {took:.1f}s, before the watchdog's reap could start, so the "
            "teardown was not wedged and this case proves nothing (the control)"
        )
        deadline = time.monotonic() + 2.0
        while psutil.pid_exists(child_pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _alive(child_pid), f"child {child_pid} outlived the engine"
    finally:
        _stop(proc)
        if _alive(child_pid):
            os.kill(child_pid, signal.SIGKILL)


#: Wedged like WEDGED_ENGINE, but it forks a fresh session-leading worker
#: AFTER the watchdog's reap has taken its first look, the way a job
#: supervisor that has not been stopped yet still claims and forks.
LATE_FORKING_ENGINE = """
import signal, subprocess, sys, threading, time
from apps.shared.shutdown_bound import QUIT_DEADLINE_S, REAP_BUDGET_S, arm_quit_watchdog

WORKER = [sys.executable, "-c", "import time; time.sleep(600)"]
WITH_EARLY_CHILD = sys.argv[1] == "early"
stop = threading.Event()

def late_fork():
    time.sleep(QUIT_DEADLINE_S - REAP_BUDGET_S + 0.05)  # just after the first look
    worker = subprocess.Popen(WORKER, start_new_session=True)
    print(worker.pid, flush=True)

def on_term(*_):
    arm_quit_watchdog()
    threading.Thread(target=late_fork, daemon=True).start()
    stop.set()

# One early child that ignores SIGTERM, so the first look finds something and
# its grace wait is the window the late fork lands in.
# Without it, the first look is EMPTY, and the late fork lands while the
# reap is only watching for one.
if WITH_EARLY_CHILD:
    early = subprocess.Popen(
        [sys.executable, "-c",
         "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
         "print('ready', flush=True); time.sleep(600)"],
        start_new_session=True, stdout=subprocess.PIPE,
    )
    early.stdout.readline()
signal.signal(signal.SIGTERM, on_term)
print("armed", flush=True)
while True:
    time.sleep(0.05)
    if stop.is_set():
        time.sleep(600)
"""


@posix_sigterm
@pytest.mark.parametrize("first_look", ["early", "empty"])
def test_the_watchdog_reaps_a_worker_forked_during_its_reap(first_look: str) -> None:
    proc = subprocess.Popen(
        [sys.executable, "-c", LATE_FORKING_ENGINE, first_look],
        cwd=REPO,
        stdout=subprocess.PIPE,
        start_new_session=True,
    )
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == b"armed"
    late_pid = 0
    try:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=QUIT_WITHIN_S + 5)
        late_pid = int(proc.stdout.readline())  # presence: the late fork happened
        deadline = time.monotonic() + 2.0
        while _alive(late_pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _alive(late_pid), f"worker {late_pid}, forked mid-reap, outlived the engine"
    finally:
        _stop(proc)
        if late_pid and _alive(late_pid):
            os.kill(late_pid, signal.SIGKILL)


#: The engine's server class, wired the way ``serve`` wires it, in front of
#: a route that blocks the event loop with synchronous work: the case where
#: uvicorn never reaches ``shutdown()``, so only the signal handler can arm
#: the watchdog.
BLOCKED_LOOP_ENGINE = """
import sys, time, uvicorn
from apps.shared.shutdown_bound import QUIT_DEADLINE_S, arm_quit_watchdog
from apps.shared.uvicorn_shutdown import EarlyShutdownServer

async def app(scope, receive, send):
    if scope["type"] != "http":
        return
    time.sleep(600)  # synchronous work on the loop, the way a blocking scan is

server = EarlyShutdownServer(
    uvicorn.Config(app, host="127.0.0.1", port=int(sys.argv[1]), lifespan="off",
                   log_level="warning", timeout_graceful_shutdown=1),
    on_shutdown_begin=lambda: None,
    on_exit_signal=lambda: arm_quit_watchdog(QUIT_DEADLINE_S),
)
server.run()
"""


@posix_sigterm
def test_the_watchdog_bounds_a_quit_while_the_event_loop_is_blocked() -> None:
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-c", BLOCKED_LOOP_ENGINE, str(port)],
        cwd=REPO,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 30
        while True:
            assert proc.poll() is None and time.monotonic() < deadline, "never listened"
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
                conn.connect()
                break
            except OSError:
                time.sleep(0.1)
        conn.request("GET", "/")  # the loop is now stuck in the handler
        time.sleep(0.5)
        assert proc.poll() is None
        started = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=QUIT_WITHIN_S + 3)
        except subprocess.TimeoutExpired:
            raise AssertionError(
                "a blocked event loop kept the engine alive past SIGTERM: the watchdog was never armed"
            ) from None
        took = time.monotonic() - started
        assert took < QUIT_DEADLINE_S + 0.2, f"took {took:.2f}s"
        conn.close()
    finally:
        _stop(proc)


#: Wedged with a thread stuck inside a real file handler's emit, holding
#: the handler's lock the way a stalled disk write does.
LOG_WEDGED_ENGINE = """
import logging, signal, sys, threading, time
from apps.shared.shutdown_bound import arm_quit_watchdog

handler = logging.FileHandler(sys.argv[1])
logging.getLogger().addHandler(handler)
logging.getLogger().setLevel(logging.INFO)
held = threading.Event()

def stuck_emit():
    handler.acquire()  # what emit() holds while its write is stalled
    held.set()
    time.sleep(600)

threading.Thread(target=stuck_emit, daemon=True).start()
held.wait()
stop = threading.Event()
signal.signal(signal.SIGTERM, lambda *_: (arm_quit_watchdog(), stop.set()))
print("armed", flush=True)
while True:
    time.sleep(0.05)
    if stop.is_set():
        time.sleep(600)
"""


@posix_sigterm
def test_the_watchdog_exits_even_when_a_log_handler_is_stuck(tmp_path: Path) -> None:
    proc = subprocess.Popen(
        [sys.executable, "-c", LOG_WEDGED_ENGINE, str(tmp_path / "engine.log")],
        cwd=REPO,
        stdout=subprocess.PIPE,
        start_new_session=True,
    )
    assert proc.stdout is not None
    try:
        assert proc.stdout.readline().strip() == b"armed"
        started = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=QUIT_WITHIN_S + 3)
        except subprocess.TimeoutExpired:
            raise AssertionError("a stuck log handler wedged the quit watchdog") from None
        took = time.monotonic() - started
        assert took < QUIT_DEADLINE_S + 0.2, f"took {took:.2f}s"
    finally:
        _stop(proc)
