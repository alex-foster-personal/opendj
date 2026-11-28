"""Reaping a group whose LEADER is already dead.

A worker that spawns children and then exits leaves the thing a group kill
exists to collect: an orphaned tree, still holding the recorded pgid, with no
leader left to identity-check. The three-way gate can never pass there, so the
reap used to report "pid N is not running" and walk away while the whole tree
kept running.

Single-line intent:
  - if a dead leader with live children reports 'not running' then the tree
    leaks silently and the row claims it was handled
  - if a leaderless group is killed WITHOUT evidence then a recycled pgid
    takes a stranger's process tree down with it
  - if an unverifiable group is skipped quietly then nobody ever learns a
    worker is still out there

Real processes throughout for POSIX process-group behavior. The Windows
dead-root cases use a typed process-table dependency at the OS boundary, while
the real identity gate and tree/reap logic remain under test; they do not prove
Windows handle ownership on a Windows runtime.
"""

from __future__ import annotations

import json
import os
import selectors
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Iterator

import psutil
import pytest

from apps.engine_core.jobs import reap as reap_module
from apps.engine_core.jobs.reap import (
    WorkerIdentity,
    process_group_exists,
    reap,
    reap_group,
    worker_tree_has_live_member,
)
from apps.engine_core.jobs.store import JobStore
from apps.shared import process_tree
from tests.waits import wait_for_external_state

_WINDOWS = sys.platform == "win32"

# The leader spawns a child in its OWN process group (no start_new_session on
# the inner Popen), prints the child's pid, and exits immediately. What is left
# behind is a live group whose leader is gone -- the C4 shape.
_LEADER_SOURCE = """
import subprocess, sys
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
print(child.pid, flush=True)
"""

_WRAPPED_WORKER_SOURCE = """
import subprocess, sys, time
from apps.shared.process_identity import set_process_identity

set_process_identity("worker", invocation_argv=sys.orig_argv)
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
print(child.pid, flush=True)
time.sleep(600)
"""


def _kill_pid(pid: int) -> None:
    try:
        psutil.Process(pid).kill()
    except psutil.NoSuchProcess:
        return


def _pid_is_running(pid: int) -> bool:
    """True only while ``pid`` is a live process, not a zombie waiting on init."""
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


@contextmanager
def _niced_worker() -> Iterator[tuple[subprocess.Popen[str], WorkerIdentity, int]]:
    """Start a real title-setting worker and always reap its process group."""
    python = str(Path(sys.executable).absolute())
    launch_argv = ["nice", "-n", "10", python, "-c", _WRAPPED_WORKER_SOURCE]
    proc = subprocess.Popen(
        launch_argv,
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    identity = WorkerIdentity.capture(proc.pid, launch_argv)
    child_pid: int | None = None
    try:
        assert proc.stdout is not None
        with selectors.DefaultSelector() as ready:
            ready.register(proc.stdout, selectors.EVENT_READ)
            if not ready.select(timeout=10):
                raise AssertionError("wrapped worker never reported its child")
            line = proc.stdout.readline()
        assert line.strip(), "wrapped worker reported an empty child pid"
        child_pid = int(line.strip())
        yield proc, identity, child_pid
    finally:
        try:
            cleanup = reap_group(identity, pinned=True)
            if not cleanup.group_cleared:
                # The identity-gated path above is the normal cleanup. This is
                # a captured, own session fallback for a worker that failed before
                # it could expose a readable identity.
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        finally:
            if child_pid is not None and _pid_is_running(child_pid):
                _kill_pid(child_pid)
            if proc.poll() is None:
                _kill_pid(proc.pid)
            proc.wait(timeout=10)
            if child_pid is not None:
                wait_for_external_state(
                    lambda: not _pid_is_running(child_pid),
                    what=f"wrapped worker child {child_pid} cleanup",
                )


class _WindowsFakeProc:
    """One process-table row for the Windows parentage boundary tests."""

    def __init__(
        self, table: _WindowsFakeTable, pid: int, ppid: int, started: float
    ) -> None:
        self.table = table
        self.pid = pid
        self.parent = ppid
        self.started = started
        self.killed = False

    def is_running(self) -> bool:
        return self.table.rows.get(self.pid) is self

    def status(self) -> str:
        return psutil.STATUS_RUNNING

    def create_time(self) -> float:
        return self.started

    def kill(self) -> None:
        if not self.is_running():
            raise psutil.NoSuchProcess(self.pid)
        self.killed = True
        del self.table.rows[self.pid]

    terminate = kill

    def wait(self, timeout: float | None = None) -> int:
        if self.is_running():
            raise psutil.TimeoutExpired(timeout or 0.0, self.pid)
        return 0


class _WindowsFakeTable:
    def __init__(self, root_pid: int, child_pid: int, started_at: float) -> None:
        self.root_pid = root_pid
        self.child = _WindowsFakeProc(self, child_pid, root_pid, started_at + 1.0)
        self.rows: dict[int, _WindowsFakeProc] = {child_pid: self.child}

    def members(
        self, root: process_tree.TreeRoot, *, trust_dead_root: bool
    ) -> tuple[_WindowsFakeProc, ...]:
        rows = [
            process_tree.ProcessRow(pid=proc.pid, ppid=proc.parent, started=proc.started)
            for proc in self.rows.values()
        ]
        pids = process_tree.tree_pids_by_parentage(
            root.pid,
            root.started_at,
            rows,
            root_pinned=trust_dead_root,
        )
        return tuple(self.rows[pid] for pid in sorted(pids))


@pytest.fixture
def windows_dead_root(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[_WindowsFakeTable, WorkerIdentity, int]:
    root_pid = 2_000_000
    while psutil.pid_exists(root_pid):
        root_pid += 1
    child_pid = root_pid + 1
    started_at = 1_000.0
    assert not psutil.pid_exists(root_pid), "the synthetic root must be absent"
    table = _WindowsFakeTable(root_pid, child_pid, started_at)
    monkeypatch.setattr(process_tree, "_WINDOWS", True)
    monkeypatch.setattr(reap_module, "_WINDOWS", True)
    monkeypatch.setattr(process_tree, "_windows_tree_members", table.members)
    monkeypatch.setattr(
        process_tree, "_root_is_ours", lambda root: root.pid in table.rows
    )
    monkeypatch.setattr(
        process_tree, "pid_is_running", lambda pid: pid in table.rows
    )
    identity = WorkerIdentity(
        pgid=root_pid,
        argv=("worker",),
        started_at=started_at,
    )
    return table, identity, child_pid


def _leaderless_group() -> tuple[int, int, float]:
    """Return (pgid, surviving child pid, spawn wall-clock).

    The leader is waited on, so it is not even a zombie: pid `pgid` is gone
    outright while the group is still live through the child.
    """
    spawned_at = time.time()
    # The leader runs the BASE interpreter: on Windows a venv python.exe is a
    # launcher whose real interpreter is a second process, and that dead
    # middle process would hide the child from the parentage walk (a limit
    # apps.shared.process_tree documents) rather than test the reap.
    leader = subprocess.Popen(
        [sys._base_executable, "-c", _LEADER_SOURCE],
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    assert leader.stdout is not None
    line = leader.stdout.readline()
    assert line.strip(), "leader never reported its child"
    child_pid = int(line.strip())
    leader.wait(timeout=10)  # reap the leader so pid `pgid` is truly gone

    wait_for_external_state(
        lambda: not psutil.pid_exists(leader.pid),
        what=f"leader pid {leader.pid} gone from the process table after wait()",
    )
    return leader.pid, child_pid, spawned_at


@pytest.fixture
def leaderless() -> tuple[int, int, float]:
    pgid, child_pid, spawned_at = _leaderless_group()
    try:
        yield pgid, child_pid, spawned_at
    finally:
        _kill_pid(child_pid)


def test_the_fixture_really_builds_a_leaderless_live_group(leaderless) -> None:
    """Guard the setup: if this shape is wrong, the tests below prove nothing."""
    pgid, child_pid, spawned_at = leaderless
    assert not psutil.pid_exists(pgid), "the leader is supposed to be gone"
    if not _WINDOWS:
        assert process_group_exists(pgid), "the group is supposed to still be live"
        assert os.getpgid(child_pid) == pgid, "the child must hold the leader's pgid"
    else:
        assert psutil.Process(child_pid).ppid() == pgid, "the child must name the dead leader"
    if not _WINDOWS:
        assert worker_tree_has_live_member(
            WorkerIdentity(pgid=pgid, argv=("x",), started_at=spawned_at)
        )


def test_a_dead_leader_with_live_children_still_gets_reaped(leaderless) -> None:
    """The whole tree goes, not just the leader that is already gone.

    Before, identity_mismatch could only ask about the leader, answered "pid N
    is not running", and reap() skipped -- leaving the child running forever
    while the row read as handled.
    """
    pgid, child_pid, spawned_at = leaderless
    identity = WorkerIdentity(
        pgid=pgid,
        argv=(sys.executable, "-c", _LEADER_SOURCE),
        started_at=spawned_at,
    )

    result = reap_group(identity)

    if _WINDOWS:
        # Nothing pins a dead recorded leader's pid on Windows, so a process
        # naming it may be a stranger's child: refused, kept, and said so.
        assert not result.group_cleared, result.outcome
        assert "unattributable" in result.outcome, result.outcome
        assert str(child_pid) in result.outcome, result.outcome
        assert psutil.pid_exists(child_pid), f"an unproven orphan was killed: {result.outcome}"
        return
    assert result.group_cleared, result.outcome
    assert "reap:" in result.outcome, result.outcome
    assert not worker_tree_has_live_member(identity), result.outcome
    wait_for_external_state(
        lambda: not _pid_is_running(child_pid),
        what=(
            f"orphaned child {child_pid} gone or zombie after reap "
            f"({result.outcome})"
        ),
    )


@pytest.mark.requirement("PROCTREE-7105")
def test_a_pinned_windows_dead_root_reaps_its_child(
    windows_dead_root: tuple[_WindowsFakeTable, WorkerIdentity, int],
) -> None:
    """[if] a pinned dead Windows root has a live child [then] reap kills it, [else stop]."""
    table, identity, child_pid = windows_dead_root

    result = reap_group(identity, pinned=True)

    assert result.group_cleared, result.outcome
    assert "reap:" in result.outcome, result.outcome
    assert table.rows == {}
    assert table.child.killed
    assert table.child.pid == child_pid


@pytest.mark.requirement("PROCTREE-7105")
def test_an_unpinned_windows_dead_root_reports_its_child(
    windows_dead_root: tuple[_WindowsFakeTable, WorkerIdentity, int],
) -> None:
    """[if] an unpinned dead Windows root has a child [then] it is unattributable, [else stop]."""
    table, identity, child_pid = windows_dead_root

    result = reap_group(identity)

    assert not result.group_cleared, result.outcome
    assert "unattributable" in result.outcome, result.outcome
    assert str(child_pid) in result.outcome, result.outcome
    assert table.rows[child_pid].killed is False


@pytest.mark.requirement("PROCTREE-7105")
def test_boot_recovery_keeps_an_unpinned_windows_child(
    tmp_path: Path,
    windows_dead_root: tuple[_WindowsFakeTable, WorkerIdentity, int],
) -> None:
    """[if] boot recovery has no worker handle [then] its child stays unreaped, [else stop]."""
    table, identity, child_pid = windows_dead_root
    store = JobStore(tmp_path / "jobs.db", boot_id="boot-a", owner_pid=os.getpid())
    try:
        result = store._reap_row(
            {
                "worker_pgid": identity.pgid,
                "worker_argv": json.dumps(list(identity.argv)),
                "worker_started_at": identity.started_at,
            }
        )
    finally:
        store.close()

    assert not result.group_cleared, result.outcome
    assert "unattributable" in result.outcome, result.outcome
    assert str(child_pid) in result.outcome, result.outcome
    assert table.rows[child_pid].killed is False


def test_a_leaderless_group_that_predates_the_spawn_is_refused(
    leaderless,
) -> None:
    """A recycled pgid must not take a stranger's tree down with it.

    Same live group, but the row claims a worker that started an hour after
    everything in it. No survivor can be a descendant of that worker, so the
    only safe answer is to refuse -- loudly, in the outcome sentence.
    """
    pgid, child_pid, spawned_at = leaderless
    identity = WorkerIdentity(
        pgid=pgid,
        argv=(sys.executable, "-c", _LEADER_SOURCE),
        started_at=spawned_at + 3600,
    )

    result = reap_group(identity)

    assert "reap skipped" in result.outcome, result.outcome
    if not _WINDOWS:
        # On Windows a process older than the recorded spawn is never part of
        # the tree at all, so there is no live group to call recycled.
        assert "recycled" in result.outcome, result.outcome
    assert result.group_cleared, "nothing of ours is in a recycled group"
    assert psutil.pid_exists(child_pid), (
        f"an unproven group was killed anyway: {result.outcome}"
    )


def test_a_dead_leader_with_no_survivors_is_simply_gone(leaderless) -> None:
    """Nothing left to kill is a clean skip, not a refusal to retry forever."""
    pgid, child_pid, spawned_at = leaderless
    _kill_pid(child_pid)
    wait_for_external_state(
        lambda: not psutil.pid_exists(child_pid),
        what=f"process group {pgid} empty after SIGKILL of its last member {child_pid}",
    )

    result = reap_group(
        WorkerIdentity(pgid=pgid, argv=("x",), started_at=spawned_at)
    )
    assert "reap skipped" in result.outcome, result.outcome
    assert result.group_cleared, result.outcome


def test_a_pgid_of_zero_is_refused_before_any_signal() -> None:
    """killpg(0, sig) signals the ENGINE'S OWN group. Never send it."""
    result = reap_group(WorkerIdentity(pgid=0, argv=("x",), started_at=1.0))
    assert "refused" in result.outcome, result.outcome
    assert result.group_cleared
    assert reap(WorkerIdentity(pgid=-1, argv=("x",), started_at=1.0)).startswith(
        "reap skipped"
    )


@pytest.mark.requirement("PROCTREE-7105")
@pytest.mark.parametrize("pinned", [False, True])
def test_a_live_stranger_leader_is_left_alone(pinned: bool) -> None:
    """[if] a live stranger owns the pid [then] it is left alone, [else stop].

    The existing leader gate still refuses; route 3 must not weaken it.
    """
    stranger = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(600)"],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        result = reap_group(
            WorkerIdentity(
                pgid=stranger.pid,
                argv=("/definitely/not/what/is/running",),
                started_at=time.time(),
            ),
            pinned=pinned,
        )
        assert "reap skipped" in result.outcome, result.outcome
        assert "does not match" in result.outcome, result.outcome
        assert stranger.poll() is None, "a stranger's group was killed"
    finally:
        _kill_pid(stranger.pid)
        stranger.wait(timeout=10)


@pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX-specific: nice and process groups are not the Windows worker contract",
)
@pytest.mark.requirement("PERFBATCH-04")
@pytest.mark.parametrize("pinned", [False, True])
def test_a_niced_worker_is_verified_and_reaped(pinned: bool) -> None:
    """[if] nice wraps a worker [then] its tree is verified and reaped, [else stop]."""
    inherited_nice = psutil.Process().nice()
    with _niced_worker() as (proc, identity, child_pid):
        target = identity.argv[3:]
        live = psutil.Process(proc.pid)
        from apps.shared.process_identity import process_command

        assert " ".join(live.cmdline()) == process_command(
            "worker", invocation_argv=target
        )
        actual_nice = live.nice()
        # POSIX nice values conventionally cap at 19; account for a runner
        # already at that ceiling instead of assuming the parent starts at 0.
        assert actual_nice >= min(inherited_nice + 10, 19)

        result = reap_group(identity, pinned=pinned)

        assert result.group_cleared, result.outcome
        assert "reap:" in result.outcome, result.outcome
        wait_for_external_state(
            lambda: not _pid_is_running(child_pid),
            what=f"wrapped worker child {child_pid} gone after reap",
        )


@pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX-specific: this matcher recognizes only the local nice wrapper",
)
@pytest.mark.requirement("PERFBATCH-04")
def test_niced_identity_match_requires_the_exact_target_argv() -> None:
    """[if] a niced identity differs [then] the reaper refuses it, [else stop]."""
    from apps.shared.process_identity import process_command

    target = ("python", "-c", "worker")
    identity = WorkerIdentity(
        pgid=1234,
        argv=("nice", "-n", "10", *target),
        started_at=1.0,
    )

    assert reap_module._niced_worker_matches(identity, target)
    assert reap_module._niced_worker_matches(
        identity, (process_command("worker", invocation_argv=target),)
    )
    assert not reap_module._niced_worker_matches(
        identity, ("nice", "-n", "9", *target)
    )
    assert not reap_module._niced_worker_matches(identity, target[:-1])
    assert not reap_module._niced_worker_matches(identity, (*target, "extra"))


@pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX-specific: nice and process groups are not the Windows worker contract",
)
@pytest.mark.requirement("PERFBATCH-04")
@pytest.mark.parametrize("mismatch", ["wrapper", "target", "creation"])
def test_niced_identity_gate_rejects_nearby_recorded_identities(mismatch: str) -> None:
    """[if] the recorded wrapper differs [then] reaping refuses it, [else stop]."""
    with _niced_worker() as (proc, identity, _child_pid):
        target = identity.argv[3:]
        if mismatch == "wrapper":
            recorded = replace(identity, argv=("nice", "-n", "9", *target))
        elif mismatch == "target":
            recorded = replace(
                identity,
                argv=("nice", "-n", "10", "/definitely/not-the-worker", *target[1:]),
            )
        else:
            recorded = replace(identity, started_at=identity.started_at + 3600)

        result = reap_group(recorded, pinned=True)

        assert result.group_cleared, result.outcome
        assert "reap skipped" in result.outcome, result.outcome
        assert proc.poll() is None, "a near-match stranger was killed"
