"""The cross-platform tree stop in apps/shared/process_groups.py: process groups
on POSIX, taskkill /T on Windows, both arms behind one seam (AGENTS.md
"Portable by default"; scripts/electron_dev.py is the caller)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from apps.shared import process_tree
from apps.shared.process_groups import (
    GROUPS_SUPPORTED,
    group_alive,
    group_gone_within,
    group_held_by,
    stop_tree,
    tree_kill_argv,
    windows_taskkill,
)

TASKKILL = "C:/Windows/System32/taskkill.exe"


def test_windows_stops_the_whole_tree_with_taskkill() -> None:
    # terminate() reaches only the direct child on Windows.
    argv = tree_kill_argv(4242, platform="win32", taskkill=TASKKILL)
    assert argv == [TASKKILL, "/T", "/F", "/PID", "4242"]


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_posix_leaves_tree_stopping_to_process_groups(platform: str) -> None:
    assert tree_kill_argv(4242, platform=platform, taskkill="/bin/taskkill") is None


def test_taskkill_is_resolved_under_the_system_root_never_on_path() -> None:
    """Codex on #6830: a sanitized or shadowing PATH must not decide which taskkill runs."""
    seen: list[str] = []

    def present(path: str) -> bool:
        seen.append(path)
        return True

    assert windows_taskkill({"SystemRoot": "C:\\Windows", "PATH": "C:\\evil"}, exists=present) == (
        "C:\\Windows\\System32\\taskkill.exe"
    )
    assert windows_taskkill({"windir": "D:\\WINNT"}, exists=present) == "D:\\WINNT\\System32\\taskkill.exe"
    assert seen == ["C:\\Windows\\System32\\taskkill.exe", "D:\\WINNT\\System32\\taskkill.exe"]


@pytest.mark.parametrize(
    ("env", "exists"),
    [
        ({"PATH": "C:\\Windows\\System32"}, True),  # no system root at all
        ({"SystemRoot": "Windows"}, True),  # a relative root
        ({"SystemRoot": "C:\\Windows"}, False),  # no taskkill.exe there
    ],
)
def test_no_taskkill_under_an_absolute_system_root_is_none(env: dict[str, str], exists: bool) -> None:
    assert windows_taskkill(env, exists=lambda _path: exists) is None


def test_windows_without_taskkill_kills_the_leader_and_warns_instead_of_aborting() -> None:
    """The caller's cleanup goes on (it judges by which tracked processes survive)."""
    leader = subprocess.Popen([sys.executable, "-c", _SLEEPER])
    try:
        warning = stop_tree(
            leader.pid, force=False, kill_leader=leader.kill, groups=False, platform="win32", taskkill=lambda: None
        )
        assert warning is not None
        assert "taskkill.exe not found" in warning
        assert leader.wait(10) is not None
    finally:
        _reap(leader, None)


_SLEEPER = "import time\nwhile True: time.sleep(0.05)\n"


def _leader_with_child(tmp_path: Path, *, new_session: bool) -> tuple[subprocess.Popen[bytes], psutil.Process]:
    """A real leader that spawned a real child, once both are running."""
    ready = tmp_path / "child.pid"
    leader_src = (
        "import pathlib, subprocess, sys, time\n"
        f"child = subprocess.Popen([sys.executable, '-c', {_SLEEPER!r}])\n"
        f"pathlib.Path({str(ready)!r}).write_text(str(child.pid))\n"
        "while True: time.sleep(0.05)\n"
    )
    leader = subprocess.Popen([sys.executable, "-c", leader_src], start_new_session=new_session)
    deadline = time.monotonic() + 20
    while not ready.exists() or not ready.read_text():
        if time.monotonic() >= deadline:
            leader.kill()
            pytest.fail("the leader never started its child")
        time.sleep(0.05)
    return leader, psutil.Process(int(ready.read_text()))


def _reap(leader: subprocess.Popen[bytes], child: psutil.Process | None) -> None:
    if leader.poll() is None:
        leader.kill()
        leader.wait(10)
    if child is not None and child.is_running():
        child.kill()


WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="Windows arm: needs taskkill.exe")


@WINDOWS_ONLY
def test_the_windows_arm_stops_the_leader_and_what_it_spawned(tmp_path: Path) -> None:
    leader, child = _leader_with_child(tmp_path, new_session=False)
    try:
        assert stop_tree(leader.pid, force=False, kill_leader=leader.kill) is None
        leader.wait(10)
        child.wait(10)
        assert not child.is_running(), "taskkill /T must reach the child, not only the leader"
    finally:
        _reap(leader, child)


@WINDOWS_ONLY
def test_a_failed_taskkill_is_reported_not_swallowed() -> None:
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait(10)
    warning = stop_tree(gone.pid, force=False, kill_leader=gone.kill)
    assert warning is not None
    assert warning.startswith("taskkill exited ")


def test_a_platform_with_neither_mechanism_kills_the_leader(tmp_path: Path) -> None:
    leader = subprocess.Popen([sys.executable, "-c", _SLEEPER])
    try:
        assert stop_tree(leader.pid, force=True, kill_leader=leader.kill, groups=False, platform="plan9") is None
        assert leader.wait(10) is not None
    finally:
        _reap(leader, None)


@pytest.mark.skipif(not GROUPS_SUPPORTED, reason="POSIX arm: needs os.killpg process groups")
@pytest.mark.parametrize("force", [False, True])
def test_the_posix_arm_stops_the_leader_and_what_it_spawned(tmp_path: Path, force: bool) -> None:
    leader, child = _leader_with_child(tmp_path, new_session=True)
    try:
        assert group_alive(leader.pid) is True
        # Control: the same live group reads False only because groups=False says none exist.
        assert group_alive(leader.pid, groups=False) is False

        assert stop_tree(leader.pid, force=force, kill_leader=leader.kill) is None

        leader.wait(10)
        child.wait(10)
        assert not child.is_running()
        assert group_alive(leader.pid) is False
    finally:
        _reap(leader, child)


def test_without_process_groups_no_group_is_ever_held(tmp_path: Path) -> None:
    """The non-POSIX arm of group_held_by: with no groups there is nothing to prove, on any platform."""
    leader, child = _leader_with_child(tmp_path, new_session=GROUPS_SUPPORTED)
    try:
        assert group_held_by(leader.pid, [child], groups=False) is False
    finally:
        _reap(leader, child)


@pytest.mark.skipif(not GROUPS_SUPPORTED, reason="POSIX arm: needs os.getpgid process groups")
def test_a_group_is_held_only_by_a_running_member_of_it(tmp_path: Path) -> None:
    """The POSIX arm: a live member holds its group; a process in another group, or a dead one, does not."""
    leader, child = _leader_with_child(tmp_path, new_session=True)
    try:
        assert group_held_by(leader.pid, [child]) is True
        # The test runner is in a different group, so it holds nothing here.
        assert group_held_by(leader.pid, [psutil.Process()]) is False
        assert group_held_by(leader.pid, []) is False
        # A process that has exited and been reaped holds nothing, even though its
        # psutil handle was taken while it ran.
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        handle = psutil.Process(gone.pid)
        gone.wait(10)
        assert group_held_by(os.getpgid(os.getpid()), [handle]) is False
    finally:
        _reap(leader, child)


def test_without_process_groups_a_group_is_always_gone() -> None:
    assert group_gone_within(4242, 0.0, groups=False) is True


@pytest.mark.skipif(not GROUPS_SUPPORTED, reason="POSIX arm: needs os.killpg process groups")
def test_a_group_whose_last_member_is_still_exiting_is_waited_for_not_reported(tmp_path: Path) -> None:
    """Codex on #6830: a member that is on its way out is given the grace, not judged at once."""
    leader = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.6)"], start_new_session=True)
    try:
        assert group_alive(leader.pid) is True  # an instant check would call it a survivor
        assert group_gone_within(leader.pid, 10.0) is True
    finally:
        _reap(leader, None)


@pytest.mark.skipif(not GROUPS_SUPPORTED, reason="POSIX arm: needs os.killpg process groups")
def test_a_group_that_outlives_the_grace_is_reported(tmp_path: Path) -> None:
    """Control: the wait ends, and a member that is really still there is still a survivor."""
    leader, child = _leader_with_child(tmp_path, new_session=True)
    try:
        assert group_gone_within(leader.pid, 0.3) is False
    finally:
        _reap(leader, child)


# ---------------------------------------------------------------------------
# apps/shared/process_tree.py, Windows arm, on a fake process table (#15362):
# the members found before CTRL_BREAK are kept until each is confirmed gone.


class _FakeProc:
    """One process-table row with psutil's identity rule: a reused pid is not this process."""

    def __init__(self, table: _FakeTable, pid: int, ppid: int, started: float) -> None:
        self.table, self.pid, self.parent, self.started = table, pid, ppid, started
        self.killed = False

    def is_running(self) -> bool:
        return self.table.rows.get(self.pid) is self

    def status(self) -> str:
        return psutil.STATUS_RUNNING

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


class _FakeTable:
    def __init__(self) -> None:
        self.rows: dict[int, _FakeProc] = {}
        self.on_break: list[int] = []
        self.reuse_on_break: dict[int, int] = {}

    def spawn(self, pid: int, ppid: int, started: float) -> _FakeProc:
        proc = _FakeProc(self, pid, ppid, started)
        self.rows[pid] = proc
        return proc

    def members(self, root: process_tree.TreeRoot, *, trust_dead_root: bool) -> tuple[_FakeProc, ...]:
        rows = [process_tree.ProcessRow(pid=p.pid, ppid=p.parent, started=p.started) for p in self.rows.values()]
        pids = process_tree.tree_pids_by_parentage(root.pid, root.started_at, rows, root_pinned=trust_dead_root)
        return tuple(self.rows[pid] for pid in sorted(pids))

    def ctrl_break(self, pid: int, sig: int) -> None:
        for gone in self.on_break:
            del self.rows[gone]
        for pid_reused, ppid in self.reuse_on_break.items():
            self.spawn(pid_reused, ppid, started=9_000.0)  # a stranger, started long after the tree


def _fake_windows(monkeypatch: pytest.MonkeyPatch, table: _FakeTable) -> process_tree.TreeRoot:
    monkeypatch.setattr(process_tree, "_WINDOWS", True)
    monkeypatch.setattr(process_tree, "_windows_tree_members", table.members)
    monkeypatch.setattr(process_tree, "_root_is_ours", lambda root: root.pid in table.rows)
    monkeypatch.setattr(process_tree, "pid_is_running", lambda pid: pid in table.rows)
    monkeypatch.setattr(signal, "CTRL_BREAK_EVENT", 1, raising=False)
    monkeypatch.setattr(process_tree.os, "kill", table.ctrl_break)
    return process_tree.TreeRoot(pid=100, started_at=1_000.0, console_group=True, pinned=True)


def _tree(table: _FakeTable) -> tuple[_FakeProc, _FakeProc, _FakeProc]:
    root = table.spawn(100, 1, 1_000.0)
    middle = table.spawn(200, 100, 1_001.0)
    grandchild = table.spawn(300, 200, 1_002.0)
    return root, middle, grandchild


@pytest.mark.requirement("PROCTREE-15855")
def test_a_child_whose_intermediate_exits_on_ctrl_break_is_forced(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a child outlives its parent on CTRL_BREAK [then] the child is forced, [else stop]."""
    table = _FakeTable()
    _, _, grandchild = _tree(table)
    table.on_break = [100, 200]  # the root and the intermediate exit; the grandchild does not
    root = _fake_windows(monkeypatch, table)

    outcome = process_tree.stop_tree(root, grace_s=0.4)

    assert outcome.forced is True
    assert "exited on CTRL_BREAK" not in outcome.sentence
    assert outcome.sentence == "process tree 100 forced because it outlived CTRL_BREAK"
    assert grandchild.killed is True


@pytest.mark.requirement("PROCTREE-15855")
def test_a_retained_member_whose_pid_was_reused_is_not_killed(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a retained pid now names another process [then] it is not killed, [else stop]."""
    table = _FakeTable()
    _, middle, grandchild = _tree(table)
    table.on_break = [100, 200]
    table.reuse_on_break = {200: 1}  # the intermediate's pid now belongs to a stranger
    root = _fake_windows(monkeypatch, table)

    outcome = process_tree.stop_tree(root, grace_s=0.4)

    stranger = table.rows[200]
    assert stranger is not middle
    assert stranger.killed is False
    assert grandchild.killed is True
    assert outcome.forced is True


@pytest.mark.requirement("PROCTREE-15855")
def test_a_tree_that_fully_exits_on_ctrl_break_is_not_forced(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the whole tree exits on CTRL_BREAK [then] the stop is not forced, [else stop]."""
    table = _FakeTable()
    procs = _tree(table)
    table.on_break = [100, 200, 300]
    root = _fake_windows(monkeypatch, table)

    outcome = process_tree.stop_tree(root, grace_s=0.4)

    assert outcome == process_tree.TreeStopOutcome("process tree 100 exited on CTRL_BREAK", forced=False)
    assert not any(proc.killed for proc in procs)
