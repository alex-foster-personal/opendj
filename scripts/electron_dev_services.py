"""Health probes, reuse guards and backend stall detection (Electron dev loop)."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import psutil

from scripts.electron_dev_config import (
    BACKEND_DOWN_GRACE_S,
    BACKEND_PROBE_S,
    READY_TIMEOUT_S,
    REPO_ROOT,
)
from scripts.electron_dev_process import reap_exited, remember_tree


def _answers(url: str) -> bool:
    """Whether `url` answers with a success (2xx). A 4xx or 5xx is a missing or rejected
    endpoint, never a live service (Sol on #6830)."""
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            return 200 <= response.status < 300
    except (urllib.error.URLError, OSError):
        return False


def _health_db(origin: str) -> str | None:
    """The state.db path the backend behind `origin` reports, or None when it does not say."""
    try:
        with urllib.request.urlopen(f"{origin}/api/v1/health", timeout=5) as response:
            payload = json.loads(response.read())
    except (urllib.error.URLError, OSError, ValueError):
        return None
    path = payload.get("state_db", {}).get("path") if isinstance(payload, dict) else None
    return path if isinstance(path, str) else None


def reuse_mismatch(what: str, origin: str, reported_db: str | None, expected_db: Path) -> str | None:
    """Why the server already on `origin` is not this worktree's, or None when it is.

    A port answering proves only that something listens there. The state.db a
    backend reports (directly, or through Vite's /api proxy) names the library
    it serves, so it is the identity a reuse must match.
    """
    if reported_db is None:
        return (
            f"[ERROR] something answers on {origin} but its /api/v1/health names no state.db, so it is not "
            f"this worktree's {what}. Stop it, or free the port."
        )
    if Path(reported_db).resolve() != expected_db.resolve():
        return (
            f"[ERROR] the {what} on {origin} serves {reported_db}, not this worktree's {expected_db}. "
            "Stop it, or free the port."
        )
    return None


def checkout_root(path: Path) -> Path | None:
    """The nearest directory at or above `path` holding a `.git` entry: the checkout it belongs to."""
    for candidate in (path, *path.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def ownership_mismatch(what: str, origin: str, cwds: list[Path] | None, worktree: Path) -> str | None:
    """Why the server on `origin` cannot be proven this worktree's, or None when it is.

    Two worktrees may serve the same library, so a matching state.db does not
    say whose checkout the server runs. The listening processes' working
    directories do: each must sit in this checkout and no other (Sol on #6830).
    Unmeasurable is a refusal, never a pass.
    """
    if not cwds:
        return (
            f"[ERROR] cannot tell which checkout the {what} on {origin} runs from (its listening process "
            "is not readable here), so it is not reused. Stop it, or free the port."
        )
    others = sorted({str(cwd) for cwd in cwds if checkout_root(cwd) != worktree.resolve()})
    if others:
        return (
            f"[ERROR] the {what} on {origin} runs from {', '.join(others)}, not this worktree ({worktree}). "
            "Stop it, or free the port."
        )
    return None


def _listener_cwds(port: int) -> list[Path] | None:
    """The working directories of the processes listening on `port`, or None when unreadable."""
    cwds: list[Path] = []
    for proc in psutil.process_iter():
        try:
            listening = any(
                conn.status == psutil.CONN_LISTEN and conn.laddr and conn.laddr.port == port
                for conn in proc.net_connections(kind="tcp")
            )
            if listening:
                cwds.append(Path(proc.cwd()).resolve())
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            continue
        except psutil.AccessDenied:
            continue  # another user's process: if it is the listener, cwds stays empty and reuse is refused
    return cwds or None


def _refuse_unless_ours(what: str, origin: str, expected_db: Path, port: int) -> None:
    mismatch = reuse_mismatch(what, origin, _health_db(origin), expected_db)
    if mismatch is None:
        mismatch = ownership_mismatch(what, origin, _listener_cwds(port), REPO_ROOT)
    if mismatch is not None:
        raise SystemExit(mismatch)


def _backend_state_db(origin: str) -> Path:
    reported = _health_db(origin)
    if reported is None:
        raise SystemExit(f"[ERROR] the backend on {origin} names no state.db in /api/v1/health")
    return Path(reported)


def _expected_state_db() -> Path:
    # The same constant a backend started here would bind (MDT_DATA_DIR-aware).
    from apps.adapters.rekordbox.config import STATE_DB

    return STATE_DB


def _wait_for(url: str, what: str, started: subprocess.Popen[bytes] | None) -> None:
    deadline = time.monotonic() + READY_TIMEOUT_S
    while time.monotonic() < deadline:
        if started is not None:
            # Before the probe and before poll() can reap a leader that died
            # mid-startup: its helpers are then still found by _stop (Codex on #6830).
            remember_tree(started)
        if _answers(url):
            return
        if started is not None and reap_exited(started) is not None:
            raise SystemExit(f"[ERROR] {what} exited with {started.returncode} before answering {url}")
        time.sleep(0.5)
    raise SystemExit(f"[ERROR] {what} did not answer {url} within {READY_TIMEOUT_S:.0f} s")


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if os.name == "posix":
            # A just-closed shell leaves TIME_WAIT on the port, which Chromium's own
            # listener binds through; only a live listener counts as taken. Not on
            # Windows, where SO_REUSEADDR would bind over a live listener too.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def _find(command: str, search: str | None = None) -> str | None:
    """`command`'s absolute path from the absolute entries of PATH (or `search`), or None.

    A relative entry such as `.` or `node_modules/.bin` would resolve against
    whatever directory a child is later started in, where the file can be missing
    or a checkout-local shadow (Codex on #6830), so it is never searched, and a
    result that is still relative is refused.
    """
    entries = (os.environ.get("PATH", "") if search is None else search).split(os.pathsep)
    absolute = os.pathsep.join(entry for entry in entries if entry and os.path.isabs(entry))
    found = shutil.which(command, path=absolute) if absolute else None
    return found if found is not None and os.path.isabs(found) else None


def _resolve(command: str, search: str | None = None) -> str:
    """`command`'s absolute path as `_find` resolves it; a missing tool ends the run."""
    found = _find(command, search)
    if found is None:
        raise SystemExit(f"[ERROR] {command} is not on PATH (only absolute PATH entries are searched)")
    return found


def _electron_binary() -> str:
    node = _resolve("node")
    result = subprocess.run(
        [node, "-p", "require('electron')"], cwd=ELECTRON_DIR, capture_output=True, text=True, check=False
    )
    path = result.stdout.strip()
    if result.returncode != 0 or not path or not Path(path).exists():
        raise SystemExit(
            "[ERROR] the Electron runtime is missing: "
            f"cd {ELECTRON_DIR.relative_to(REPO_ROOT)} && pnpm install --frozen-lockfile\n{result.stderr}"
        )
    return path


def dead_service(started: list[tuple[subprocess.Popen[bytes], str]]) -> str | None:
    """The error for the first owned backend or Vite process that has exited, or None while all run.

    The window keeps running against a dead page otherwise, and Ctrl+C would
    later exit 0 over a failed service (Sol on #6830).
    """
    for process, what in started:
        if reap_exited(process) is not None:
            return f"[ERROR] the {what} this command started exited with {process.returncode}; stopping"
    return None


def backend_stall(
    answered: bool, down_since: float | None, now: float, grace_s: float = BACKEND_DOWN_GRACE_S
) -> tuple[float | None, str | None]:
    """(when the backend went down, or None while it answers; the error once it has been down past grace_s).

    The reload parent stays alive when an edit leaves a module that fails to
    import, so polling the process alone misses a dead API (Sol on #6830).
    """
    if answered:
        return None, None
    since = now if down_since is None else down_since
    if now - since < grace_s:
        return since, None
    return since, (
        f"[ERROR] the backend this command started has not answered /api/v1/health for {now - since:.0f} s "
        "(its reload worker likely failed to import); stopping"
    )


class _BackendProbe:
    """Probes a started backend's health every BACKEND_PROBE_S and reports a stall past the grace."""

    def __init__(self, url: str | None) -> None:
        self._url = url
        self._down_since: float | None = None
        self._next = 0.0

    def error(self) -> str | None:
        now = time.monotonic()
        if self._url is None or now < self._next:
            return None
        self._next = now + BACKEND_PROBE_S
        self._down_since, message = backend_stall(_answers(self._url), self._down_since, now)
        return message
