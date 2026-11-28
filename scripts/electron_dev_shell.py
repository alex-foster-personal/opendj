"""Shell TypeScript build/watch and per-child environment (Electron dev loop)."""

from __future__ import annotations

import contextlib
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from apps.engine_core.parent_watch import PARENT_FILE_NAME

from scripts.electron_dev_config import WATCH_POLL_S
from scripts.electron_dev_launch import LaunchPlan
from scripts.electron_dev_process import _run_setup, _spawn, _stop, reap_exited, remember_tree
from scripts.electron_dev_services import _BackendProbe, _answers, _wait_for, dead_service
from scripts.electron_dev_timings import TimingsLog
from scripts.server_owner_guard import process_namespace


@dataclass(frozen=True)
class ShellBuild:
    """How the watch loop rebuilds the shell, and its sources as of the build the window runs."""

    argv: list[str]
    shell_dir: Path
    stamp: frozenset[tuple[str, float]]
    env: dict[str, str]


def shell_registration_dir(reported_db: str | None) -> Path | None:
    """The data dir a backend reporting `reported_db` reads `.engine.parent` from, or None when it names none."""
    if reported_db is None:
        return None
    state_db = Path(reported_db)
    # As the backend's data_dir_from_state_db: <data>/state/state.db, else the db's own dir.
    return state_db.parent.parent if state_db.parent.name == "state" else state_db.parent


def write_shell_registration(data_dir: Path, pid: int) -> Path:
    """Register `pid` as the shell in `data_dir` exactly as writeParentFile does: the pid, a newline, mode 0600."""
    path = data_dir / PARENT_FILE_NAME
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(f"{pid}\n")
    os.chmod(path, 0o600)
    return path


class ShellRegistrar:
    """Keeps `.engine.parent` naming the live dev window, so the perf monitor counts its tree (PERF-DIAG-9545).

    The window is a sibling of the backend, not its descendant, so only the
    registration brings it into the process family. `data_dir` is None for a
    run that does not own the backend: such a run writes nothing. The pid is
    never stamped as OPENDJ_PARENT_PID, which would arm the backend's parent
    watch and stop it with the window.
    """

    def __init__(self, data_dir: Path | None) -> None:
        self.data_dir = data_dir
        self._written: int | None = None

    def record(self, pid: int) -> None:
        """Point the registration at `pid`, a window already started (the check rejects a pid younger than the file)."""
        if self.data_dir is None:
            return
        try:
            write_shell_registration(self.data_dir, pid)
        except OSError as err:
            print(f"[WARN] could not register the window in {self.data_dir}: {err}", flush=True)
            return
        self._written = pid

    def clear(self) -> None:
        """Remove the registration this run wrote, unless something has since rewritten it."""
        if self.data_dir is None or self._written is None:
            return
        path = self.data_dir / PARENT_FILE_NAME
        with contextlib.suppress(OSError, ValueError):
            if int(path.read_text(encoding="utf-8").strip()) == self._written:
                path.unlink()
        self._written = None


def shell_build_argv(pnpm: str) -> list[str]:
    """The command that compiles the shell, run in the shell's directory."""
    return [pnpm, "exec", "tsc", "-p", "tsconfig.json"]


def _build_shell(build: list[str], shell_dir: Path, env: dict[str, str]) -> bool:
    started = time.monotonic()
    if _run_setup(build, "shell build", service="shell-build", cwd=shell_dir, env=env) != 0:
        print("[ERROR] shell TypeScript did not compile", flush=True)
        return False
    print(f"[OK] shell built in {time.monotonic() - started:.1f} s", flush=True)
    return True


def shell_sources_stamp(src: Path) -> frozenset[tuple[str, float]]:
    """Every shell source with its mtime, so an add, edit or delete each changes it.

    A max-mtime stamp missed deleting any file but the newest one.
    """
    stamp: set[tuple[str, float]] = set()
    for path in src.rglob("*.ts"):
        try:
            stamp.add((str(path), path.stat().st_mtime))
        except FileNotFoundError:
            continue  # gone between listing and stat (an atomic save): its absence is the change
    return frozenset(stamp)


def window_exit_status(returncode: int) -> int:
    """The recipe's exit status once the window closes: a crash must not read as success."""
    return 0 if returncode == 0 else 1


def child_env(environ: dict[str, str], service: str, namespace: str) -> dict[str, str]:
    """A child's environment carrying its own AF_SERVICE_ID, never an inherited one.

    `.dev.` rather than `.test.`: these are a developer's live servers, which the
    orphan reaper must not collect; the id makes a survivor attributable.
    """
    return {**environ, "AF_SERVICE_ID": f"{namespace}.dev.electron-dev.{service}"}


#: A timings log with no path: records nothing, for runs without --timings.
_NO_TIMINGS = TimingsLog(None)


def _watch_shell(
    windows: list[subprocess.Popen[bytes]],
    plan: LaunchPlan,
    *,
    cdp: str,
    shell: ShellBuild,
    no_watch: bool,
    started: list[tuple[subprocess.Popen[bytes], str]],
    backend_health: str | None = None,
    registrar: ShellRegistrar | None = None,
    timings: TimingsLog = _NO_TIMINGS,
) -> int:
    """Relaunch the window on shell edits until it closes; `windows` holds the live one.

    A rebuild that fails stops the window rather than leaving the previous build
    up, so nothing can drive stale code over CDP; the next edit that compiles
    relaunches it. While it is stopped `windows` is empty, so the cleanup never
    signals a reaped window whose pid may since have been reused (Codex on #6830).
    `shell.stamp` is the sources as they were before the build the window runs, so
    an edit saved while that build or the window's startup ran still relaunches it.
    Each successful rebuild records `shell_rebuild` with `rebuild_ms`, from the
    edit being seen to the relaunched window answering, on `timings` (#9388).
    """
    shell_src = shell.shell_dir / "src"
    stamp = shell.stamp
    probe = _BackendProbe(backend_health)
    while True:
        time.sleep(WATCH_POLL_S)
        for process in [*windows, *(process for process, _ in started)]:
            remember_tree(process)
        died = dead_service(started) or probe.error()
        if died is not None:
            print(died, flush=True)
            return 1
        if windows and reap_exited(windows[0]) is not None:
            window = windows[0]
            status = window_exit_status(window.returncode)
            tag = "[OK]" if status == 0 else "[ERROR]"
            print(f"{tag} the window closed (exit {window.returncode}); stopping", flush=True)
            return status
        if no_watch:
            continue
        latest = shell_sources_stamp(shell_src)
        if latest == stamp:
            continue
        stamp = latest
        print("[INFO] shell source changed; rebuilding", flush=True)
        rebuild_started = time.monotonic()
        if not _build_shell(shell.argv, shell.shell_dir, shell.env):
            if windows:
                _stop(windows.pop(), "Electron")
            print("[ERROR] window stopped until the shell compiles; fix the source to relaunch", flush=True)
            continue
        relaunch_started = time.monotonic()
        if windows:
            _stop(windows.pop(), "Electron")
        _spawn(plan.argv, env=plan.env, service="electron", register=windows.append)
        _wait_for(f"{cdp}/json/version", "Electron", windows[0])
        if registrar is not None:
            registrar.record(windows[0].pid)
        print(f"[OK] relaunched in {time.monotonic() - relaunch_started:.1f} s", flush=True)
        timings.event("shell_rebuild", rebuild_ms=int((time.monotonic() - rebuild_started) * 1000))
