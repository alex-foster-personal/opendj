"""Boot and quit helpers for the bounded-engine-quit tests (W43, INSTALL-33).

Not a test module. Imported by test_quit_is_bounded and test_quit_watchdog.
"""

from __future__ import annotations

import http.client
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import psutil
import pytest

#: Only the cases that deliver a real SIGTERM to a process are POSIX-only;
#: the stop-window cases use threads and monotonic time and run everywhere.
posix_sigterm = pytest.mark.skipif(sys.platform == "win32", reason="POSIX SIGTERM delivery to the engine process")

REPO = Path(__file__).resolve().parents[2]
#: The user-visible target from the W43 order: a quit inside 3 s.
QUIT_WITHIN_S: float = 3.0
#: The long poll the installed app's page holds open (AGENT-19).
LONG_POLL_MS: int = 20_000


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _boot(tmp_path: Path, entry: list[str] | None = None) -> tuple[subprocess.Popen[bytes], int]:
    """The real ``serve``; ``entry`` replaces ``-m apps.engine_core`` to wrap it."""
    port = _free_port()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    log = (tmp_path / "engine.log").open("w")
    proc = subprocess.Popen(
        [
            sys.executable,
            *(entry or ["-m", "apps.engine_core"]),
            "serve",
            "--data-dir",
            str(data_dir),
            "--port",
            str(port),
        ],
        cwd=REPO,
        # Launched the way the desktop shell launches it (engine.rs), whose
        # warning-log pair also turns on the INFO log the shutdown lines use.
        env={
            **os.environ,
            "MDT_LIBRARY_MODE": "local",
            "OPENDJ_ENGINE_WARN_LOG": str(tmp_path / "engine-warn.log"),
            "OPENDJ_ENGINE_LOG_BOOT_ID": f"shell-{os.getpid()}-{int(time.time() * 1000)}",
        },
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        assert proc.poll() is None, (tmp_path / "engine.log").read_text()[-2000:]
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=1)
        except OSError:
            time.sleep(0.2)
        else:
            return proc, port
    proc.kill()
    proc.wait()
    raise AssertionError("the engine never answered /api/v1/health")


def _open_page(port: int) -> None:
    """Publish a UI mirror, which is what makes the page's long poll legal."""
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/v1/state/ui-mirror",
        data=b'{"client_open": true}',
        method="PUT",
        headers={"Content-Type": "application/json"},
    )
    assert urllib.request.urlopen(request, timeout=5).status == 202


def _hold_long_poll(port: int) -> http.client.HTTPConnection:
    """Start the page's long poll and prove it is still held when we return."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    conn.request("GET", f"/api/v1/commands/next?wait_ms={LONG_POLL_MS}")
    time.sleep(1.0)
    conn.sock.setblocking(False)
    try:
        with pytest.raises(BlockingIOError):
            conn.sock.recv(1)  # no response yet: the poll is being held
    finally:
        conn.sock.setblocking(True)
    return conn


def _quit(proc: subprocess.Popen[bytes]) -> tuple[float | None, list[int]]:
    """SIGTERM the engine's group as the shell does; report the time and leftovers."""
    descendants = psutil.Process(proc.pid).children(recursive=True)
    started = time.monotonic()
    os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(timeout=QUIT_WITHIN_S + 25)
    except subprocess.TimeoutExpired:
        return None, [child.pid for child in descendants if child.is_running()]
    took = time.monotonic() - started
    time.sleep(0.2)
    return took, [child.pid for child in descendants if child.is_running()]


def _stop(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is None:
        proc.kill()
        proc.wait()


def _windows(log_text: str) -> dict[str, str]:
    """``{group label: "<shared|own> window <deadline>"}`` from the shutdown log."""
    found = re.findall(r"\[shutdown\] (\w+ lifespan): .*\[(\w+ window [\d.]+)\]", log_text)
    return dict(found)


def _alive(pid: int) -> bool:
    """True only while ``pid`` is a live process, not a reaped zombie."""
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
