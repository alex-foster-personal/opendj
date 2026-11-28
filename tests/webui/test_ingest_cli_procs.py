"""Shutdown stops the pipeline CLIs a refresh job has running (quit hang, Fri 2 Oct 2026).

[if] the engine shuts down mid-step [then] the CLI and its pool workers keep running after the app is gone, [else stop].

On demon-llama an engine stopped by a plain SIGTERM left the analysis CLI's
pool workers running after the app was gone, and they blocked the DMG
installer. These cases drive real processes: a CLI stand-in that starts a
grandchild, the way ``apps.analysis.run`` starts its pool.

Regression lines:
  - if stop_all leaves the CLI's descendants running then the pool workers
    outlive the engine -> broken
  - if the stopped CLI reads as exit 0 then a killed step reports success -> broken
  - if stop_all touches a process nobody registered then it kills work it does
    not own -> broken (the overshoot)
  - if stop_all waits per CLI or per wait instead of once overall then two
    CLIs that ignore SIGTERM outlast the shell's grace -> broken
  - if a finished step stays registered then shutdown signals a dead pid -> broken
  - if the lifespan never calls stop_all then none of this runs -> broken
  - if a step that starts after stop_all is accepted then it outlives the
    engine with its pool -> broken
  - if a pool worker forked after the descendant snapshot is left alive then
    it holds the CLI's stdout and the step outlives the stop -> broken
  - if a new lifespan does not reopen the registry then every refresh step
    of the next app is stopped at once -> broken (the overshoot)
  - if a CLI from an earlier epoch is accepted once the registry reopens then
    a drain the old lifespan could not stop runs under the next -> broken
  - if a CLI from the current epoch is refused then every waiting drain is
    stopped -> broken (the overshoot)
  - if the Windows signal test evaluates signal.SIGKILL then the suite
    raises AttributeError before the nt assertions run -> broken
  - if the kill rung signals a pgid whose leader create_time does not match
    then shutdown kills a session it does not own -> broken
  - if two leaders spawned in the same second share a start fingerprint
    then a reused pgid is killed on a coarse clock -> broken
  - if two reads of one live leader disagree on the pidfd inode
    then the kill rung refuses its own group -> broken
  - if a dead leader with no pidfd still signals a newer numeric group
    then a reused pgid is killed from member create_time alone -> broken
"""
from __future__ import annotations

import contextlib
import errno
import os
import signal
import subprocess
import sys
import threading
import time

import psutil
import pytest
from fastapi.testclient import TestClient

from apps.webui.server import app as app_mod
from apps.webui.server.routes import ingest_cli_procs, ingest_job
from tests.waits import THREAD_HANG_GUARD_S

pytestmark = pytest.mark.requirement("INSTALL-33")

# A CLI stand-in: starts a long-lived grandchild, prints its pid, then waits.
_CLI_WITH_POOL = (
    "import subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
    "print(child.pid, flush=True)\n"
    "time.sleep(60)\n"
)


# The same CLI, but it and its grandchild both ignore SIGTERM.
_STUBBORN_CLI_WITH_POOL = (
    "import signal, subprocess, sys, time\n"
    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    "child = subprocess.Popen([sys.executable, '-c', "
    "'import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
    "print(1, flush=True); time.sleep(60)'], stdout=subprocess.PIPE)\n"
    "child.stdout.readline()\n"
    "print(child.pid, flush=True)\n"
    "time.sleep(60)\n"
)


# Forks a worker only inside SIGTERM, after stop_all has snapshotted children.
_LATE_FORK_CLI = (
    "import os, signal, sys, time\n"
    "pidfile = sys.argv[1]\n"
    "def _on_term(_signum, _frame):\n"
    "    child = os.fork()\n"
    "    if child == 0:\n"
    "        signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    "        time.sleep(60)\n"
    "        os._exit(0)\n"
    "    with open(pidfile, 'w') as fh:\n"
    "        fh.write(str(child))\n"
    "        fh.flush()\n"
    "        os.fsync(fh.fileno())\n"
    "    os._exit(0)\n"
    "signal.signal(signal.SIGTERM, _on_term)\n"
    "print('ready', flush=True)\n"
    "time.sleep(60)\n"
)


def _start_cli(source: str = _CLI_WITH_POOL) -> tuple[subprocess.Popen[str], int]:
    proc = subprocess.Popen(
        [sys.executable, "-c", source], stdout=subprocess.PIPE, text=True
    )
    assert proc.stdout is not None
    grandchild = int(proc.stdout.readline())
    return proc, grandchild


def _gone(pid: int, within_s: float = 10.0) -> bool:
    deadline = time.monotonic() + within_s
    while time.monotonic() < deadline:
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        time.sleep(0.05)
    return False


def _kill(proc: subprocess.Popen[str], pid: int) -> None:
    for target in (pid, proc.pid):
        with contextlib.suppress(psutil.NoSuchProcess):
            psutil.Process(target).kill()
    proc.wait()


@pytest.fixture(autouse=True)
def _open_registry() -> None:
    # stop_all closes the registry for the rest of the process, as a real
    # shutdown does; each case starts from a freshly started app's state.
    ingest_cli_procs.reopen()


def test_stop_all_stops_the_cli_and_its_descendants() -> None:
    proc, grandchild = _start_cli()
    try:
        ingest_cli_procs.register(proc)
        assert psutil.pid_exists(grandchild), "control: the grandchild must be running"

        assert ingest_cli_procs.stop_all() == 1

        assert proc.poll() is not None, "the CLI is still running"
        assert proc.returncode != 0, f"a stopped CLI read as exit {proc.returncode}"
        assert _gone(grandchild), "the CLI's grandchild outlived the shutdown"
    finally:
        _kill(proc, grandchild)


def test_stop_all_is_bounded_when_every_cli_ignores_sigterm() -> None:
    started = [_start_cli(_STUBBORN_CLI_WITH_POOL) for _ in range(2)]
    try:
        for proc, _ in started:
            ingest_cli_procs.register(proc)

        began = time.monotonic()
        assert ingest_cli_procs.stop_all() == 2
        took = time.monotonic() - began

        # Waiting tree by tree would take at least 2 * STOP_GRACE_S here.
        assert took <= ingest_cli_procs.STOP_ALL_MAX_S + 0.5, f"stop_all took {took:.1f}s"
        for proc, grandchild in started:
            assert proc.poll() is not None, "a stubborn CLI is still running"
            assert proc.returncode != 0
            assert _gone(grandchild), "a stubborn grandchild outlived the shutdown"
    finally:
        for proc, grandchild in started:
            _kill(proc, grandchild)


def _pidfd_open_refuses(monkeypatch: pytest.MonkeyPatch, pid: int) -> None:
    """The kernel's answer once `pid` names another process's non-leader thread."""
    real = os.pidfd_open

    def refuse(target: int, flags: int = 0) -> int:
        if target == pid:
            raise OSError(errno.EINVAL, "Invalid argument")
        return real(target, flags)

    monkeypatch.setattr(os, "pidfd_open", refuse)


@pytest.mark.skipif(not hasattr(os, "pidfd_open"), reason="pidfd_open is a Linux syscall")
def test_a_dead_member_whose_pid_a_thread_took_reads_as_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pool worker that died before the wait, its pid now a thread elsewhere (CI, Fri 30 Oct 2026)."""
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    member = psutil.Process(proc.pid)
    proc.kill()
    proc.wait()
    _pidfd_open_refuses(monkeypatch, proc.pid)
    with pytest.raises(OSError) as raw:
        psutil.wait_procs([member], timeout=0.5)
    assert raw.value.errno == errno.EINVAL, "control: psutil's own wait must hit the refused pidfd"

    assert ingest_cli_procs._wait([], [member], 1.0) == []


@pytest.mark.skipif(not hasattr(os, "pidfd_open"), reason="pidfd_open is a Linux syscall")
def test_an_einval_on_a_live_member_is_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """EINVAL that drops no member is some other fault and must surface, not loop or vanish."""
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        member = psutil.Process(proc.pid)
        _pidfd_open_refuses(monkeypatch, proc.pid)
        with pytest.raises(OSError) as raised:
            ingest_cli_procs._wait([], [member], 1.0)
        assert raised.value.errno == errno.EINVAL
    finally:
        proc.kill()
        proc.wait()


def test_stop_all_leaves_unregistered_processes_alone() -> None:
    proc, grandchild = _start_cli()
    try:
        ingest_cli_procs.register(proc)
        ingest_cli_procs.unregister(proc)

        assert ingest_cli_procs.stop_all() == 0

        assert proc.poll() is None, "stop_all killed a CLI it no longer owned"
        assert psutil.pid_exists(grandchild)
    finally:
        _kill(proc, grandchild)


def _run_cli_in_thread(source: str) -> tuple[threading.Thread, ingest_job._RefreshJob, list[BaseException]]:
    job = ingest_job._RefreshJob(started_at=time.time(), steps=[])
    raised: list[BaseException] = []

    def _step() -> None:
        try:
            ingest_job._run_cli(job, [sys.executable, "-c", source])
        except BaseException as exc:  # noqa: BLE001 - handed back to the test
            raised.append(exc)

    thread = threading.Thread(target=_step, daemon=True)
    thread.start()
    return thread, job, raised


def _grandchild_from_log(job: ingest_job._RefreshJob, within_s: float = 30.0) -> int:
    deadline = time.monotonic() + within_s
    while time.monotonic() < deadline:
        for line in list(job.log):
            last = line.rsplit(" ", 1)[-1]
            if last.isdigit():
                return int(last)
        time.sleep(0.05)
    raise AssertionError(f"the CLI never printed its grandchild pid: {job.log!r}")


def test_a_finished_step_leaves_nothing_registered() -> None:
    thread, _job, raised = _run_cli_in_thread("print('ok')")
    thread.join(timeout=30)
    assert not thread.is_alive() and raised == []
    assert ingest_cli_procs.stop_all() == 0, "a finished step stayed registered"


def test_the_lifespan_stops_a_running_step_and_its_pool(tmp_path) -> None:
    armed = app_mod.create_app(
        state_db_path=str(tmp_path / "state" / "state.db"), mount_frontend=False,
        port=18735, frontend_port=19735,
    )
    with TestClient(armed) as client:
        assert client.get("/api/v1/health").status_code == 200
        thread, job, raised = _run_cli_in_thread(_CLI_WITH_POOL)
        grandchild = _grandchild_from_log(job)
        assert thread.is_alive(), "the step ended before shutdown"
    try:
        thread.join(timeout=30)
        assert _gone(grandchild), "the lifespan shutdown left the pool worker running"
        assert not thread.is_alive(), "the lifespan shutdown left the step running"
        assert raised, "a step stopped by shutdown read as success"
        assert ingest_cli_procs.stop_all() == 0, "the stopped step stayed registered"
    finally:
        with contextlib.suppress(psutil.NoSuchProcess):
            psutil.Process(grandchild).kill()


def test_a_step_started_after_stop_all_is_stopped_at_once() -> None:
    assert ingest_cli_procs.stop_all() == 0
    thread, job, raised = _run_cli_in_thread(_CLI_WITH_POOL)
    thread.join(timeout=THREAD_HANG_GUARD_S)
    assert not thread.is_alive(), (
        f"HANG: a step started after shutdown kept running past {THREAD_HANG_GUARD_S}s"
    )
    assert raised, "a step stopped at registration read as success"
    for line in list(job.log):
        last = line.rsplit(" ", 1)[-1]
        if last.isdigit():
            assert _gone(int(last)), "its pool worker outlived the stop"


def test_posix_stop_signal_is_none_on_windows() -> None:
    """Windows assertions always run. POSIX signal constants are not read there.

    ``signal.SIGKILL`` does not exist on Windows, so the comparisons below
    would raise AttributeError before the nt branch was checked. ``signal.SIGTERM``
    is left unread on Windows for the same reason. The test itself is not skipped.
    """
    assert ingest_cli_procs.posix_stop_signal(True, "nt") is None
    assert ingest_cli_procs.posix_stop_signal(False, "nt") is None
    if os.name != "nt":
        assert ingest_cli_procs.posix_stop_signal(False, "posix") == signal.SIGTERM
        assert ingest_cli_procs.posix_stop_signal(True, "posix") == signal.SIGKILL


@pytest.mark.skipif(os.name == "nt", reason="process groups and fork are POSIX")
def test_a_worker_missed_by_the_snapshot_is_stopped_at_once(tmp_path) -> None:
    """A worker forked after the child snapshot must still die with the CLI.

    stop_all looks at the CLI's children once, then signals that list. This
    CLI forks only inside its SIGTERM handler, after that look, so the
    snapshot is empty. The captured process group is what stops the worker.
    """
    pidfile = tmp_path / "late-worker.pid"
    proc = subprocess.Popen(
        [sys.executable, "-c", _LATE_FORK_CLI, str(pidfile)],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    grandchild = proc.pid
    try:
        assert proc.stdout is not None
        line = proc.stdout.readline()
        assert "ready" in line, f"the CLI never armed: {line!r}"
        assert os.getpgid(proc.pid) == proc.pid, "the CLI does not lead its group"

        ingest_cli_procs.register(proc)
        assert ingest_cli_procs.stop_all() == 1

        grandchild = int(pidfile.read_text().strip())
        assert proc.poll() is not None, "the CLI is still running"
        assert _gone(grandchild), "the late worker outlived the kill rung"
    finally:
        _kill(proc, grandchild)


def _close_pin(group: ingest_cli_procs._CapturedGroup | None) -> None:
    if group is None or group.leader_pidfd is None:
        return
    with contextlib.suppress(OSError):
        os.close(group.leader_pidfd)


def _stop_if_running(proc: subprocess.Popen[bytes] | None) -> None:
    """SIGKILL a child this test spawned, and only while that Popen still owns it.

    ``poll() is None`` means the child is still ours. Killing by a bare pid
    after ``wait`` can hit a recycled pid this test does not own.
    """
    if proc is None or proc.poll() is not None:
        return
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=10)


@pytest.mark.skipif(
    os.name == "nt",
    reason=(
        "process-group identity is the POSIX SIGKILL rung; Windows has no "
        "SIGKILL and stop uses proc.kill()"
    ),
)
def test_a_reused_pgid_is_refused_when_leader_create_time_differs() -> None:
    """A session leader whose create_time is not the recorded one is not signalled.

    Spawn a leader, record its identity, let it exit, then spawn a second
    session leader we control. The helper is asked about that second pgid
    with the first leader's create_time. Nothing here waits for the kernel
    to recycle a pid into a process this test did not start.
    """
    leader = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    new_leader: subprocess.Popen[bytes] | None = None
    group: ingest_cli_procs._CapturedGroup | None = None
    try:
        group = ingest_cli_procs._capture_group(leader)
        assert group is not None, "the leader does not lead its own group"
        assert group.leader_pid == leader.pid
        assert group.pgid == leader.pid
        leader.kill()
        leader.wait(timeout=10)

        new_leader = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        assert os.getpgid(new_leader.pid) == new_leader.pid, "the new CLI does not lead its group"
        live_started = ingest_cli_procs.read_leader_start(new_leader.pid)
        assert live_started is not None, "the new leader's start fingerprint cannot be read"
        assert live_started != group.fingerprint, (
            "the new leader's start fingerprint matched the recorded one "
            f"({live_started!r} vs {group.fingerprint!r}), so the "
            "refusal would not be exercised"
        )
        mismatched = ingest_cli_procs._CapturedGroup(
            pgid=new_leader.pid,
            leader_pid=new_leader.pid,
            started_at=group.started_at,
            fingerprint=group.fingerprint,
        )
        reason = ingest_cli_procs._signal_kill_if_ours(mismatched, signal.SIGKILL)
        assert reason is not None, (
            "the helper signalled a pgid whose leader create_time does not match"
        )
        assert "create_time" in reason, reason
        assert "does not match" in reason, reason
        assert new_leader.poll() is None, "a session leader this test spawned was signalled"
    finally:
        _close_pin(group)
        _stop_if_running(new_leader)
        _stop_if_running(leader)


@pytest.mark.skipif(sys.platform != "linux", reason="pidfd pin is Linux")
def test_a_dead_leader_without_a_pidfd_does_not_signal_a_newer_group() -> None:
    """Member create_time is not proof once the recorded leader is gone.

    The leader pid is dead and its pidfd is closed. The numeric group under
    test is a different session this test spawned. The kill rung must refuse
    it. Nothing here waits for the kernel to recycle a pid.
    """
    leader = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    new_leader: subprocess.Popen[bytes] | None = None
    group: ingest_cli_procs._CapturedGroup | None = None
    try:
        group = ingest_cli_procs._capture_group(leader)
        assert group is not None, "the leader does not lead its own group"
        leader.kill()
        leader.wait(timeout=10)
        _close_pin(group)
        group = ingest_cli_procs._CapturedGroup(
            pgid=group.pgid,
            leader_pid=group.leader_pid,
            started_at=group.started_at,
            fingerprint=group.fingerprint,
            leader_pidfd=None,
        )

        new_leader = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        unpinned = ingest_cli_procs._CapturedGroup(
            pgid=new_leader.pid,
            leader_pid=leader.pid,
            started_at=group.started_at,
            fingerprint=group.fingerprint,
            leader_pidfd=None,
        )
        reason = ingest_cli_procs._signal_kill_if_ours(unpinned, signal.SIGKILL)
        assert reason is not None, (
            "the helper signalled a newer group after the recorded leader was gone"
        )
        assert "no pidfd" in reason, reason
        assert new_leader.poll() is None, "a session leader this test spawned was signalled"
    finally:
        _close_pin(group)
        _stop_if_running(new_leader)
        _stop_if_running(leader)


@pytest.mark.skipif(
    os.name == "nt",
    reason=(
        "process-group identity is the POSIX SIGKILL rung; Windows has no "
        "SIGKILL and stop uses proc.kill()"
    ),
)
def test_two_leaders_spawned_within_the_same_second_have_different_fingerprints() -> None:
    """Two session leaders started back to back do not share a start fingerprint.

    The spawn gap is left inside one second on purpose. A fingerprint truncated
    to whole seconds collides here; the product clock must not.
    """
    opened = time.time()
    first = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    second: subprocess.Popen[bytes] | None = None
    try:
        second = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        elapsed = time.time() - opened
        assert elapsed < 1.0, (
            f"the two leaders were spawned {elapsed:.3f}s apart, so this is "
            "not a same-second control"
        )
        first_id = ingest_cli_procs.read_leader_start(first.pid)
        second_id = ingest_cli_procs.read_leader_start(second.pid)
        assert first_id is not None, "the first leader's start fingerprint cannot be read"
        assert second_id is not None, "the second leader's start fingerprint cannot be read"
        assert first_id != second_id, (
            "two leaders spawned "
            f"{elapsed:.3f}s apart share start fingerprint {first_id!r}"
        )
        again = ingest_cli_procs.read_leader_start(first.pid)
        assert again == first_id, (
            "two reads of one live leader disagreed: "
            f"{first_id!r} then {again!r}"
        )
    finally:
        _stop_if_running(second)
        _stop_if_running(first)


def test_a_stubborn_cli_registered_after_stop_all_is_killed_without_grace() -> None:
    # The late stop runs after stop_all has returned, so nothing waits on it:
    # a SIGTERM grace there can be cut short by the interpreter exiting, which
    # would leave a CLI that ignores SIGTERM alive. It must not need one.
    assert ingest_cli_procs.stop_all() == 0
    proc, grandchild = _start_cli(_STUBBORN_CLI_WITH_POOL)
    try:
        started = time.monotonic()
        assert ingest_cli_procs.register(proc) is False
        elapsed = time.monotonic() - started
        assert proc.poll() is not None, "the late CLI outlived its registration"
        assert _gone(grandchild, within_s=0.5), "its worker outlived the late stop"
        assert elapsed < ingest_cli_procs.STOP_GRACE_S, (
            f"the late stop took {elapsed:.1f}s, so it waited out a SIGTERM grace"
        )
    finally:
        _kill(proc, grandchild)


def test_a_new_lifespan_reopens_the_registry(tmp_path) -> None:
    assert ingest_cli_procs.stop_all() == 0
    armed = app_mod.create_app(
        state_db_path=str(tmp_path / "state" / "state.db"), mount_frontend=False,
        port=18736, frontend_port=19736,
    )
    with TestClient(armed):
        thread, _job, raised = _run_cli_in_thread("print('ok')")
        thread.join(timeout=30)
    assert not thread.is_alive() and raised == [], f"the next app's step was refused: {raised!r}"


def test_a_cli_from_an_earlier_epoch_is_refused_even_once_the_registry_reopened() -> None:
    """A thread that captured the epoch, then waited through a stop and a reopen (PR #5054)."""
    open_epoch = ingest_cli_procs.epoch()
    assert ingest_cli_procs.stop_all() == 0
    # Captured while shutdown had the registry closed: that lifespan, not the next.
    closed_epoch = ingest_cli_procs.epoch()
    ingest_cli_procs.reopen()
    stale = [_start_cli(), _start_cli()]
    current, current_grandchild = _start_cli()
    try:
        for (proc, grandchild), started_in in zip(stale, (open_epoch, closed_epoch), strict=True):
            assert ingest_cli_procs.register(proc, started_in=started_in) is False, started_in
            assert proc.poll() is not None, "the earlier epoch's CLI outlived its registration"
            assert _gone(grandchild), "its worker outlived the refusal"
        # CONTROL: a CLI from the current epoch is accepted, and stop_all owns it.
        assert ingest_cli_procs.register(current, started_in=ingest_cli_procs.epoch()) is True
        assert current.poll() is None
        assert ingest_cli_procs.stop_all() == 1
        assert _gone(current_grandchild), "the accepted CLI was not the registry's to stop"
    finally:
        for proc, grandchild in stale:
            _kill(proc, grandchild)
        _kill(current, current_grandchild)
