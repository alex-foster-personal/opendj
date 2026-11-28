"""A user quit ends the engine in seconds, with nothing left behind (W43, INSTALL-33).

[if] a long poll is open at SIGTERM [then] the quit stalls and the poll 500s, [else stop].

Seen on silver, Wed 7 Oct 2026, quitting the installed app built from main
2411a8f2: the shell logged ``engine pgid 46209 exited 13341ms after SIGTERM``
and then ``SIGKILLed processes left behind by the exited engine``, and a
``GET /api/v1/commands/next?wait_ms=20000`` long poll answered 500. These
cases boot the real, unmodified ``serve`` entry point against a real
``/performance`` long poll and send it a real SIGTERM.

Regression lines:
  - if a held long poll is not released when shutdown starts then the quit
    costs the whole graceful window and the poll is cancelled as a 500 ->
    broken
  - if releasing it also ends a long poll on a RUNNING engine then the
    AGENT-19 hold is gone (the overshoot control) -> broken
  - if the quit leaves a descendant process behind then the shell's group
    SIGKILL cannot reach a job worker that leads its own session -> broken
  - if the watchdog does not end a wedged shutdown then a quit has no bound
    at all -> broken
  - if the watchdog starts its reap AT the deadline then a child that ignores
    SIGTERM pushes the quit past it -> broken
  - if nested teardown groups each get their own stop window then their waits
    add up again, and a late group is never even told to stop -> broken
  - if the real engine's lifespans stop sharing one window then its own log
    shows two windows on a quit -> broken
  - if the watchdog's reap looks for children only once, or stops looking at
    the first empty look, then a worker forked while it runs outlives the
    engine -> broken
  - if an agent order is still waiting for a page at SIGTERM and does not
    answer 503 engine_quitting then it hangs until uvicorn cancels it -> broken
  - if the watchdog is armed on the event loop rather than in the signal
    handler then a loop blocked by synchronous work is never bounded -> broken
  - if the watchdog waits on a logging handler then a thread stuck mid-emit
    wedges the watchdog itself -> broken
  - if a subprocess can start after the quit's SIGTERM, or a child forked
    another way is still alive when the engine exits, then the shell SIGKILLs
    it as left behind (alpha.1, quitting mid-analysis) -> broken
"""

from __future__ import annotations

import http.client
import json
import os
import re
import signal
import threading
import time
from pathlib import Path

import pytest
from starlette.datastructures import State

from apps.shared.shutdown_bound import (
    STOP_STEPS_DEADLINE_S,
    begin_stop_window,
    run_stop_steps,
)
from tests.engine_core.quit_bounded_helpers import (
    QUIT_WITHIN_S,
    REPO,
    _alive,
    _boot,
    _hold_long_poll,
    _open_page,
    _quit,
    _stop,
    _windows,
    posix_sigterm,
)

pytestmark = [
    pytest.mark.requirement("INSTALL-33"),
    pytest.mark.requirement("INSTALL-36"),
]


@posix_sigterm
def test_a_quit_with_a_page_long_poll_open_is_fast_and_clean(tmp_path: Path) -> None:
    proc, port = _boot(tmp_path)
    try:
        _open_page(port)
        conn = _hold_long_poll(port)
        took, left_behind = _quit(proc)
        assert took is not None, "the engine was still running 28s after SIGTERM"
        assert took < QUIT_WITHIN_S, f"quit took {took:.1f}s, over the {QUIT_WITHIN_S}s target"
        assert not left_behind, f"processes left behind by the exited engine: {left_behind}"
        # The held poll ends like a hold that ran out, not as a cancelled task.
        answer = conn.getresponse()
        assert answer.status == 200, f"the held long poll answered {answer.status}"
        answer.read()
        conn.close()
    finally:
        _stop(proc)


@posix_sigterm
def test_the_real_lifespans_share_one_stop_window_on_a_quit(tmp_path: Path) -> None:
    """The production nesting, not a model of it: engine and legacy stops, one window."""
    proc, _port = _boot(tmp_path)
    try:
        took, left_behind = _quit(proc)
        assert took is not None and took < QUIT_WITHIN_S, took
        assert not left_behind, left_behind
    finally:
        _stop(proc)
    windows = _windows((tmp_path / "engine.log").read_text())
    # Presence first: both groups ran and logged, so an empty match cannot pass.
    assert set(windows) == {"engine lifespan", "webui lifespan"}, windows
    assert windows["engine lifespan"].startswith("shared window "), windows
    assert windows["webui lifespan"] == windows["engine lifespan"], (
        f"the legacy lifespan's stops took a window of their own: {windows}"
    )


@posix_sigterm
def test_a_pending_agent_order_answers_engine_quitting_on_a_quit(tmp_path: Path) -> None:
    """A real POST /commands, waiting for a page that never claims it, at SIGTERM."""
    proc, port = _boot(tmp_path)
    try:
        _open_page(port)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        conn.request(
            "POST",
            "/api/v1/commands",
            body=json.dumps({"single": {"type": "play", "deck": 1, "playing": True}}),
            headers={"Content-Type": "application/json"},
        )
        time.sleep(1.0)
        conn.sock.setblocking(False)
        try:
            with pytest.raises(BlockingIOError):
                conn.sock.recv(1)  # presence: the order is still waiting
        finally:
            conn.sock.setblocking(True)
        took, left_behind = _quit(proc)
        assert took is not None and took < QUIT_WITHIN_S, took
        assert not left_behind, left_behind
        answer = conn.getresponse()
        body = json.loads(answer.read())
        conn.close()
        assert answer.status == 503, (answer.status, body)
        assert body["reason"] == "engine_quitting", body
    finally:
        _stop(proc)


#: The real ``serve``, trying to start children once its shutdown has begun,
#: after the quit's SIGTERM reached the group, so nothing would ever signal
#: them. That is what the ahead-analysis drain did when the SIGTERM ended its
#: queue CLI mid-run, and the shell then SIGKILLed it as left behind. A
#: ``subprocess`` start must be refused outright; a ``multiprocessing`` spawn
#: raises no audit event, so it gets through and the final reap must end it.
LATE_FORK_SERVE = """
import multiprocessing, subprocess, sys, time
import apps.webui.server.routes.commands as commands

close = commands.close_order_broker

def close_and_fork(app):
    close(app)
    try:
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    except Exception as exc:
        print("popen-refused", type(exc).__name__, flush=True)
    else:
        print("popen-started", flush=True)
    child = multiprocessing.get_context("spawn").Process(target=time.sleep, args=(600,))
    child.start()
    print("late-child", child.pid, flush=True)

commands.close_order_broker = close_and_fork
from apps.engine_core.__main__ import main
if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
"""


@posix_sigterm
def test_nothing_started_during_the_quit_outlives_the_engine(tmp_path: Path) -> None:
    script = tmp_path / "late_fork_serve.py"
    # A file, not ``-c``: a spawn child re-imports its parent's main module.
    script.write_text(f"import sys\nsys.path.insert(0, {str(REPO)!r})\n" + LATE_FORK_SERVE)
    proc, _port = _boot(tmp_path, [str(script)])
    late_pid = 0
    try:
        took, _ = _quit(proc)
        assert took is not None and took < QUIT_WITHIN_S, took
        log_text = (tmp_path / "engine.log").read_text()
        assert "popen-refused SpawnAfterQuit" in log_text, (
            "if a subprocess can still start after the quit's SIGTERM then broken"
        )
        found = re.search(r"late-child (\d+)", log_text)
        assert found, "presence: the unaudited late fork never happened, so this proves nothing"
        late_pid = int(found.group(1))
        # At once, not eventually: the shell sweeps the group as soon as the
        # engine is reaped, and anything alive then is SIGKILLed as left behind.
        assert not _alive(late_pid), f"child {late_pid}, forked during the quit, outlived the engine"
    finally:
        _stop(proc)
        if late_pid and _alive(late_pid):
            os.kill(late_pid, signal.SIGKILL)


def test_a_running_engine_still_holds_a_long_poll(tmp_path: Path) -> None:
    """The overshoot control: releasing polls at shutdown must not end them at rest."""
    proc, port = _boot(tmp_path)
    try:
        _open_page(port)
        conn = _hold_long_poll(port)  # its own assertion: still held after 1 s
        conn.close()
        assert proc.poll() is None
    finally:
        _stop(proc)


def _slow_stop(seconds: float, started: list[str], name: str) -> tuple[str, object]:
    def stop() -> None:
        started.append(name)
        time.sleep(seconds)

    return name, stop


def test_nested_stop_groups_share_one_window_and_all_start() -> None:
    """Two groups in turn, both wedged, still finish inside ONE window, and both start."""
    state = State()
    deadline = begin_stop_window(state)
    assert begin_stop_window(state) == deadline  # opened once, then shared
    started: list[str] = []
    began = time.monotonic()
    first = run_stop_steps("outer", [_slow_stop(5.0, started, "a")], deadline=deadline)
    second = run_stop_steps("inner", [_slow_stop(5.0, started, "b")], deadline=deadline)
    took = time.monotonic() - began
    assert first == ["a"] and second == ["b"]
    assert took < STOP_STEPS_DEADLINE_S + 0.3, f"two groups took {took:.2f}s in one window"
    deadline_wait = time.monotonic() + 1.0
    while len(started) < 2 and time.monotonic() < deadline_wait:
        time.sleep(0.01)
    assert sorted(started) == ["a", "b"], "a group past the deadline was never told to stop"


def test_a_group_without_a_window_still_gets_its_own() -> None:
    """The standalone control: no shared window means the default bound, not zero."""
    finished = threading.Event()
    began = time.monotonic()
    overran = run_stop_steps("standalone", [("quick", lambda: (time.sleep(0.2), finished.set()))])
    assert overran == [] and finished.is_set(), "a 0.2 s stop was not waited for"
    assert time.monotonic() - began < STOP_STEPS_DEADLINE_S
