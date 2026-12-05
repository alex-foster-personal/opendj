"""``serve`` exits non-zero when the app fails to start (windows-parity FOLLOW-UPS R4).

uvicorn's ``Server.serve`` returns normally after "Application startup failed",
so ``_serve`` used to return ``EXIT_OK`` and a supervisor read a crash as a
clean quit. Each case runs the real ``_serve`` in a child Python with
``create_daemon_app`` replaced by an app whose lifespan either raises at
startup or starts cleanly; only the app is a stand-in, never ``_serve``.

The control asks the running server to exit through uvicorn's programmatic
``should_exit``, not a signal: on SIGTERM uvicorn re-raises the signal once
``serve`` returns, so the process dies by the signal and no exit code is
returned at all. The server class is wrapped only to record its instance.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from apps.engine_core.__main__ import EXIT_LOCKED, EXIT_OK, EXIT_REFUSED, EXIT_STARTUP_FAILED

REPO = Path(__file__).resolve().parents[2]

CHILD = """
import contextlib, sys
from pathlib import Path

from fastapi import FastAPI

import apps.engine_core.__main__ as engine_main
import apps.engine_core.app as engine_app
import apps.engine_core.boot as engine_boot
from apps.engine_core.config import EngineConfig

data_dir, port, mode = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
servers = []


class Recorded(engine_boot.EarlyShutdownServer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        servers.append(self)


def stand_in(cfg, *, lock):
    @contextlib.asynccontextmanager
    async def lifespan(app):
        if mode == "fail":
            raise RuntimeError("stand-in startup failure")
        yield

    app = FastAPI(lifespan=lifespan)
    app.state.contract_rev = "test"

    @app.get("/api/v1/health")
    def health():
        return {"ok": True}

    @app.post("/quit")
    def quit_server():
        servers[0].should_exit = True
        return {"ok": True}

    return app


engine_app.create_daemon_app = stand_in
engine_boot.EarlyShutdownServer = Recorded
sys.exit(engine_boot.serve(EngineConfig(data_dir=data_dir, port=port), log_level="warning", machine_name=None))
"""


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start(tmp_path: Path, mode: str, port: int) -> subprocess.Popen[str]:
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    env = {**os.environ, "MDT_LIBRARY_MODE": "local"}
    env.pop("OPENDJ_ENGINE_WARN_LOG", None)
    env.pop("OPENDJ_ENGINE_LOG_BOOT_ID", None)
    return subprocess.Popen(
        [sys.executable, "-c", CHILD, str(data_dir), str(port), mode],
        cwd=REPO,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )


@pytest.mark.requirement("INSTALL-15824")
def test_a_failed_startup_exits_startup_failed_with_one_error_line(tmp_path: Path) -> None:
    """[if] _serve runs an app whose lifespan startup raises [then] it returns EXIT_STARTUP_FAILED, unlike every other exit code, with one [ERROR] line saying the engine failed to start, [else stop]."""
    proc = _start(tmp_path, "fail", _free_port())
    _, stderr = proc.communicate(timeout=120)

    assert proc.returncode == EXIT_STARTUP_FAILED
    assert EXIT_STARTUP_FAILED not in {EXIT_OK, EXIT_LOCKED, EXIT_REFUSED}
    errors = [line for line in stderr.splitlines() if line.startswith("[ERROR]")]
    assert len(errors) == 1, stderr[-2000:]
    assert "failed to start" in errors[0]


@pytest.mark.requirement("INSTALL-15824")
def test_a_failed_startup_releases_the_engine_lock(tmp_path: Path) -> None:
    """[if] a failed-startup run finishes [then] the engine lock is released, so the next boot is not refused as locked, [else stop]."""
    first = _start(tmp_path, "fail", _free_port())
    first.communicate(timeout=120)
    assert first.returncode == EXIT_STARTUP_FAILED

    again = _start(tmp_path, "fail", _free_port())
    _, stderr = again.communicate(timeout=120)
    assert again.returncode == EXIT_STARTUP_FAILED, stderr[-2000:]
    assert again.returncode != EXIT_LOCKED


@pytest.mark.requirement("INSTALL-15824")
def test_an_app_that_starts_and_is_asked_to_quit_still_exits_ok(tmp_path: Path) -> None:
    """[if] the app starts and is then asked to exit [then] _serve still returns EXIT_OK, [else stop]."""
    port = _free_port()
    proc = _start(tmp_path, "ok", port)
    try:
        deadline = time.monotonic() + 60
        while True:
            assert proc.poll() is None, proc.stderr.read()[-2000:] if proc.stderr else ""
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=1)
                break
            except OSError:
                assert time.monotonic() < deadline, "the stand-in app never answered"
                time.sleep(0.2)
        quit_request = urllib.request.Request(f"http://127.0.0.1:{port}/quit", method="POST")
        urllib.request.urlopen(quit_request, timeout=5)
        _, stderr = proc.communicate(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()

    assert proc.returncode == EXIT_OK, stderr[-2000:]
