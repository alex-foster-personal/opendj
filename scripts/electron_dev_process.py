"""Process spawn, trees and cleanup for the Electron dev loop."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

import psutil

from apps.shared.process_groups import (
    GROUPS_SUPPORTED,
    group_alive,
    group_gone_within,
    group_held_by,
    live_group_members,
    stop_tree,
)
from scripts.electron_dev_config import REPO_ROOT
from scripts.server_owner_guard import process_namespace


def _run_setup(argv: list[str], what: str, *, service: str, cwd: Path, env: dict[str, str]) -> int:
    """Run a setup command to completion through the same tree lifecycle as the services; its exit code.

    A Ctrl+C or SIGTERM while it runs stops its descendants too (pnpm's node/tsc,
    the fixture builder's uv children), rather than leaving them writing after
    this command exits (Codex on #6830). `env` is required, so a setup child gets
    the claimed ports like every service does, never the pair Just exported (Sol P1 on #6830).
    """
    spawned: list[subprocess.Popen[bytes]] = []
    try:
        return _spawn(argv, service=service, cwd=cwd, env=env, register=spawned.append).wait()
    except BaseException:
        for process in spawned:
            _stop(process, what)
        raise


#: POSIX: every child leads its own process group, so stopping it also stops
#: what it spawned (uvicorn's reloader worker, esbuild, Electron's helpers,
#: the app under xvfb-run). Windows has no process groups and stops the tree
#: with taskkill instead; both arms live in apps/shared/process_groups.py.
_GROUPS = GROUPS_SUPPORTED


@contextlib.contextmanager
def _stops_deferred() -> Iterator[None]:
    """Hold Ctrl+C and SIGTERM until the block ends, then deliver the first one that came.

    A stop that lands between a child's creation and its registration would unwind
    to a cleanup that has no handle on it, leaving that tree running (Sol P1 on
    #6830). Only Python's handlers are swapped, so the child starts with the default
    dispositions, never a blocked mask. Off the main thread, where handlers cannot
    be set, nothing is deferred (the watch loop runs on one only in tests).
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    caught: list[signal.Signals] = []
    stops = (signal.SIGINT, signal.SIGTERM)
    previous = {sig: signal.signal(sig, lambda signum, _frame: caught.append(signal.Signals(signum))) for sig in stops}
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        if caught:
            handler = previous[caught[0]]
            if callable(handler):
                handler(caught[0], None)
            elif handler == signal.SIG_DFL:
                signal.raise_signal(caught[0])


def _spawn(
    argv: list[str],
    *,
    service: str,
    env: dict[str, str] | None = None,
    register: Callable[[subprocess.Popen[bytes]], object] | None = None,
    **kwargs: object,
) -> subprocess.Popen[bytes]:
    """Start a child and hand it to `register` before any stop can interrupt in between."""
    from scripts.electron_dev_shell import child_env

    child = child_env(dict(os.environ) if env is None else env, service, process_namespace(REPO_ROOT))
    with _stops_deferred():
        spawned_at = time.time()
        process = subprocess.Popen(argv, start_new_session=_GROUPS, env=child, **kwargs)  # type: ignore[call-overload]
        # The child's own start time, on the clock its descendants' start times are read
        # from: Linux derives those from boot time, which can sit a second off time.time().
        with contextlib.suppress(psutil.Error):
            spawned_at = psutil.Process(process.pid).create_time()
        _SPAWNED_AT[process.pid] = spawned_at
        if register is not None:
            register(process)
    return process


#: When each child was spawned, by pid: the floor below which a process naming a reaped
#: leader as its parent cannot be one that leader started.
_SPAWNED_AT: dict[int, float] = {}


def orphans_of(
    leader_pid: int, since: float, exclude: set[int], procs: Iterable[dict[str, Any]] | None = None
) -> list[int]:
    """Live descendants of `leader_pid` by recorded parent pid that started at or after `since`.

    Windows never reparents a child whose parent exits, so after the leader is reaped
    this is the only trace of a descendant it started after the last snapshot, nested
    ones included (Sol P1 on #6830). Excluded (tracked) processes are walked through
    but not reported.
    """
    if procs is None:
        procs = (proc.info for proc in psutil.process_iter(["pid", "ppid", "create_time"]))
    children: dict[int, list[tuple[int, float]]] = {}
    for info in procs:
        started = info.get("create_time") or 0.0
        if started >= since and info.get("pid") != leader_pid:
            children.setdefault(info.get("ppid") or 0, []).append((info["pid"], started))
    found: set[int] = set()
    frontier = [(leader_pid, since)]
    while frontier:
        parent, parent_started = frontier.pop()
        for pid, started in children.get(parent, []):
            # A child older than the process now holding its parent's pid was started by
            # an earlier holder of that pid, so it is not part of this tree.
            if pid not in found and started >= parent_started:
                found.add(pid)
                frontier.append((pid, started))
    return sorted(found - exclude)


def _signal(process: subprocess.Popen[bytes], *, force: bool) -> None:
    failure = stop_tree(process.pid, force=force, kill_leader=process.kill)
    if failure:
        # The tree stop is the only thing that reaches a descendant started after the
        # snapshot, so not reaching the tree fails the cleanup (Sol P1 on #6830).
        _cleanup_failed(f"[ERROR] {failure}; an untracked descendant may still be running, stop it by hand")


def _signal_pinned(
    process: subprocess.Popen[bytes], tracked: list[psutil.Process], *, force: bool, groups: bool
) -> bool:
    """Signal `process`'s tree by its leader's pid, only while that pid provably names it; whether it was sent.

    An unreaped leader keeps its pid, so it is signalled as is. A reaped one's
    group id stays this run's only while a tracked member holds it, and a check
    followed by a signal is not atomic: the member could exit in between and free
    the id for an unrelated group (Sol P1 on #6830). So the member is stopped
    first, re-checked, and resumed only after the group signal has been sent.
    """
    if reap_exited(process, groups=groups) is None:
        _signal(process, force=force)
        return True
    if not groups:
        return False
    # A leader reaped just now had its group's members remembered first; they hold the id too.
    for proc in [*tracked, *_REMEMBERED.get(process.pid, {}).values()]:
        if not group_held_by(process.pid, [proc]):
            continue
        try:
            proc.suspend()  # psutil refuses a pid reused since it was tracked
        except psutil.NoSuchProcess:
            continue
        try:
            # SIGSTOP lands asynchronously, so the member is re-checked only once it has
            # stopped; stopped, it cannot leave the group, so the id stays reserved.
            if _stopped_within(proc, PIN_STOP_TIMEOUT_S) and group_held_by(process.pid, [proc]):
                _signal(process, force=force)
                return True
        finally:
            with contextlib.suppress(psutil.NoSuchProcess):
                proc.resume()
    return False


#: How long `_signal_pinned` waits for a member it suspended to report stopped.
PIN_STOP_TIMEOUT_S = 1.0


def _stopped_within(proc: psutil.Process, timeout_s: float) -> bool:
    """Whether `proc` reports stopped within `timeout_s`; False once it is gone."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            if proc.status() == psutil.STATUS_STOPPED:
                return True
        except psutil.NoSuchProcess:
            return False
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.005)


#: How long a stopped tree gets to exit after SIGTERM, and again after SIGKILL.
STOP_GRACE_S = 10.0

#: Cleanup failures this run, so the command exits nonzero after them.
_CLEANUP_FAILURES: list[str] = []


def _cleanup_failed(message: str) -> None:
    _CLEANUP_FAILURES.append(message)
    print(message, flush=True)


def exit_status(main_status: int, cleanup_failures: list[str]) -> int:
    """The command's exit status: a failed cleanup turns a clean exit into 1."""
    return main_status or (1 if cleanup_failures else 0)


def _tree(pid: int) -> list[psutil.Process]:
    """The process and every descendant, taken before anything is signalled."""
    try:
        root = psutil.Process(pid)
        return [root, *root.children(recursive=True)]
    except psutil.NoSuchProcess:
        return []


#: Every process seen in each started tree, by leader pid. Refreshed before the
#: watch loop polls a leader, because polling reaps an exited leader and then
#: neither `_tree()` nor `taskkill /T` can find what it left behind (Codex and
#: Sol on #6830). POSIX also signals the process group, which outlives its leader.
_REMEMBERED: dict[int, dict[int, psutil.Process]] = {}


def _live_tree(process: subprocess.Popen[bytes]) -> list[psutil.Process]:
    """`process`'s tree, or nothing once it has been reaped.

    An unreaped child keeps its pid, even as a zombie, so the pid is still ours
    while `returncode` is None. After the reap the pid can name an unrelated process,
    and walking it would hand that process's tree to `_stop` (Codex on #6830).
    This never polls: a poll would reap a leader that exited since the last snapshot
    before its tree was read, losing what it started meanwhile (Sol P1 on #6830).
    The callers poll after it.
    """
    return _tree(process.pid) if process.returncode is None else []


def remember_tree(process: subprocess.Popen[bytes]) -> None:
    """Add `process`'s current descendants to what `_stop` will wait on and kill."""
    known = _REMEMBERED.setdefault(process.pid, {})
    for proc in _live_tree(process):
        known.setdefault(proc.pid, proc)


def reap_exited(process: subprocess.Popen[bytes], *, groups: bool = _GROUPS) -> int | None:
    """`process.poll()`, except that an exited POSIX leader's group is remembered before the reap.

    Until it is reaped, an exited leader is a zombie that still holds its pid and
    its process-group id, so every live member of that group is provably this
    run's, a helper it started after the last `remember_tree` included. Once
    reaped, the id names this run's group only while a tracked member holds it,
    so a helper nothing tracked would be left running (Sol P1 on #6830). So a
    leader is reaped only after it is seen to have exited and its group has been
    remembered; one still running is not polled at all. Without groups the leader
    is polled as is: the open process handle keeps its pid from being reused, and
    `_stop` finds what it left by parent pid.
    """
    if process.returncode is not None or not groups:
        return process.poll()
    try:
        if psutil.Process(process.pid).status() != psutil.STATUS_ZOMBIE:
            return None
    except psutil.NoSuchProcess:
        return process.poll()
    remember_tree(process)
    known = _REMEMBERED.setdefault(process.pid, {})
    for proc in live_group_members(process.pid):
        known.setdefault(proc.pid, proc)
    return process.poll()


def _tracked(process: subprocess.Popen[bytes]) -> list[psutil.Process]:
    """The live tree plus every remembered descendant, each process once.

    A remembered entry wins over a fresh one with the same pid: psutil pins it
    to the create time it was seen with, so a reused pid cannot replace it.
    """
    merged = dict(_REMEMBERED.pop(process.pid, {}))
    for proc in _live_tree(process):
        merged.setdefault(proc.pid, proc)
    return list(merged.values())


def _wait_gone(procs: list[psutil.Process], timeout_s: float) -> list[psutil.Process]:
    """The processes in `procs` still running after up to `timeout_s`; a zombie counts as gone.

    Polled rather than `psutil.wait_procs`: on Linux that opens a pidfd per process,
    and `pidfd_open` answers EINVAL for one caught mid-reap by its new parent, which
    a helper reparented to init can be right after the SIGTERM (seen on CI for #6830).
    Polling also leaves the direct child's reap to `Popen.wait`, which keeps its exit code.
    """
    deadline = time.monotonic() + timeout_s
    while True:
        alive = [proc for proc in procs if _running(proc)]
        if not alive or time.monotonic() >= deadline:
            return alive
        time.sleep(0.05)


def survivors_message(what: str, alive: list[int]) -> str | None:
    """The cleanup failure for processes still alive after a kill, or None when all are gone."""
    if not alive:
        return None
    pids = ", ".join(str(pid) for pid in sorted(alive))
    return f"[ERROR] {what} left process(es) {pids} alive after a kill; they may hold ports, stop them by hand"


def _stop(
    process: subprocess.Popen[bytes] | None,
    what: str,
    *,
    grace_s: float = STOP_GRACE_S,
    groups: bool = _GROUPS,
) -> None:
    """End `process` and its whole tree, judged by which tracked processes are still alive.

    The tree is snapshotted first, so a descendant that outlives its parent
    (a uvicorn reload worker, an Electron helper) is still waited on and
    killed, and so is one remembered by `remember_tree` whose leader has
    already exited. On POSIX the process group is signalled too, which also
    reaches a descendant started after the snapshot; without groups each
    tracked process is signalled directly.
    """
    if process is None:
        return
    reap_exited(process, groups=groups)
    tracked = _tracked(process)
    # The leader's pid, and with it the group id and `taskkill /T` root, is only
    # this run's while it is provably so; otherwise each tracked process is
    # signalled on its own, which psutil checks against its start time.
    by_leader = _leader_is_ours(process, tracked, groups=groups) and _signal_pinned(
        process, tracked, force=False, groups=groups
    )
    # A leader that exited during the checks above had its group remembered as it was reaped.
    seen = {proc.pid for proc in tracked}
    tracked += [proc for pid, proc in _REMEMBERED.pop(process.pid, {}).items() if pid not in seen]
    # A reaped leader whose group nothing tracked holds any more: members it started
    # after the last snapshot are out of reach, since the id cannot be proven ours.
    unreached = groups and not by_leader and process.poll() is not None
    # Without groups, a reaped leader leaves no tree to walk for what it started after
    # the last snapshot; its children still name it as parent, so they are stopped below.
    orphaned = not groups and process.poll() is not None
    if not (by_leader and groups):
        for proc in tracked:
            with contextlib.suppress(psutil.NoSuchProcess):
                proc.terminate()
    alive = _wait_gone(tracked, grace_s)
    alive = [proc for proc in alive if _running(proc)]
    group_left = by_leader and _group_alive(process.pid)
    unproven = False
    if alive or group_left:
        print(f"[WARN] {what} ignored SIGTERM for {grace_s:.0f} s; killing it", flush=True)
        if by_leader:
            # The group must still be proven ours when the kill goes out, not just at the start.
            by_leader = _signal_pinned(process, tracked, force=True, groups=groups)
            # Losing that proof with members still in the group means they were never
            # killed, so it is a failure, never a reason to skip the check (Codex on #6830).
            unproven = group_left and not by_leader
        for proc in alive:
            with contextlib.suppress(psutil.NoSuchProcess):
                proc.kill()
        alive = _wait_gone(alive, grace_s)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=1)  # reap the direct child so it is not left a zombie
    failure = survivors_message(what, [proc.pid for proc in alive if _running(proc)])
    # The group gets the same grace to empty as the tracked processes did: a member
    # spawned after the snapshot is still dying from the SIGKILL above, not surviving it.
    if failure is None and by_leader and not group_gone_within(process.pid, grace_s):
        failure = f"[ERROR] {what}'s process group {process.pid} survived a kill; stop it by hand"
    # They are never signalled, but they are looked for once the tracked tree is gone,
    # so a run that left one holding a port does not report a clean stop (Sol P1 on #6830).
    if failure is None and unreached and not group_gone_within(process.pid, grace_s, groups=groups):
        failure = (
            f"[ERROR] {what} exited before its process group {process.pid} was proven this run's, and the group "
            "still has members nothing tracked; they were not signalled, stop them by hand if they are this run's"
        )
    if failure is None and orphaned:
        failure = _stop_orphans(process, what, tracked, grace_s)
    if failure is None and unproven:
        failure = (
            f"[ERROR] {what}'s process group {process.pid} still had members after SIGTERM, but nothing this run "
            "tracked held it any more, so it was not killed; stop them by hand"
        )
    if failure:
        _cleanup_failed(failure)


def _stop_orphans(
    process: subprocess.Popen[bytes], what: str, tracked: list[psutil.Process], grace_s: float
) -> str | None:
    """Stop the live descendants a leader reaped without groups left untracked; the failure, or None.

    The open `Popen` handle keeps the leader's pid from being reused, so a process
    naming it as parent that started after the spawn was started by the leader
    (Sol P1 on #6830). Each is pinned to the start time it was found with before
    it is signalled, so a pid reused since the listing is left alone.
    """
    since = _SPAWNED_AT.get(process.pid, 0.0)
    left: list[psutil.Process] = []
    for pid in orphans_of(process.pid, since, {proc.pid for proc in tracked}):
        with contextlib.suppress(psutil.NoSuchProcess):
            proc = psutil.Process(pid)
            if proc.create_time() >= since:
                left.append(proc)
    if not left:
        return None
    print(f"[WARN] {what} exited before it was stopped; stopping what it left: {[p.pid for p in left]}", flush=True)
    for proc in left:
        with contextlib.suppress(psutil.NoSuchProcess):
            proc.terminate()
    alive = _wait_gone(left, grace_s)
    for proc in alive:
        with contextlib.suppress(psutil.NoSuchProcess):
            proc.kill()
    alive = _wait_gone(alive, grace_s)
    return survivors_message(what, [proc.pid for proc in alive if _running(proc)])


def _leader_is_ours(process: subprocess.Popen[bytes], tracked: list[psutil.Process], *, groups: bool) -> bool:
    """Whether signalling by the leader's pid (its process group, or `taskkill /T`) still reaches only this run.

    Until the leader is reaped its pid cannot be reused, so the answer is yes.
    Once reaped, its number is free: on POSIX it stays reserved only while a
    member of its group holds it, so the group is still ours exactly when a
    tracked process (identity-checked by psutil against its start time) is in
    it. Otherwise the number may now name an unrelated process or group, and
    signalling it could kill someone else's work (Sol P1 on #6830).
    """
    if reap_exited(process, groups=groups) is None:
        return True
    return group_held_by(process.pid, [*tracked, *_REMEMBERED.get(process.pid, {}).values()], groups=groups)


def _running(proc: psutil.Process) -> bool:
    """Alive and not a zombie: a zombie holds no ports, it only awaits its parent's reap."""
    try:
        # is_running() also rejects a pid reused since `proc` was taken (start time differs).
        return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _group_alive(pgid: int) -> bool:
    """Whether any live (non-zombie) process is still in process group `pgid`."""
    return group_alive(pgid)
