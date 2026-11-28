"""Cross-verb exit-code contract for ``opendj`` (issue #3776, LIBM-11).

[if] opendj runs as a subprocess [then] each documented exit code is observed, [else stop].

Each case spawns ``python -m apps.opendj_cli`` with a child environment built from
temporary data, config, and XDG directories. Port config is never patched in-process.
"""

from __future__ import annotations

import inspect
import json
import os
import socket
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from apps import opendj_cli as pkg
from apps.opendj_cli import (
    EXIT_BLOCKED,
    EXIT_CONFIRMED,
    EXIT_CONFLICT,
    EXIT_FAILED,
    EXIT_NO_ENGINE,
    EXIT_NO_PAGE,
    EXIT_OK,
    EXIT_PRECONDITION,
    EXIT_TIMEOUT,
    EXIT_UNCONFIRMED,
    api_cli,
)
from tests.opendj_cli.conftest import Engine, PerformancePage
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = pytest.mark.requirement("LIBM-11")

REPO_ROOT = Path(__file__).resolve().parents[2]
SETTLE_CONFIRM = "30"
_ASSERTED_EXIT_CODES = {0, 1, 2, 3, 4, 5, 6}

_PROXY_VARS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)


def _child_env(tmp_path: Path, *, live_lock: Path | None = None) -> dict[str, str]:
    env = os.environ.copy()
    data = tmp_path / "data"
    xdg = tmp_path / "xdg"
    config = tmp_path / "config"
    home = tmp_path / "home"
    localappdata = tmp_path / "localappdata"
    for directory in (data, xdg, config, home, localappdata):
        directory.mkdir(parents=True, exist_ok=True)
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["MDT_DATA_DIR"] = str(data)
    env["XDG_DATA_HOME"] = str(xdg)
    env["XDG_CONFIG_HOME"] = str(config)
    env["HOME"] = str(home)
    env["LOCALAPPDATA"] = str(localappdata)
    env["NO_PROXY"] = "127.0.0.1,localhost"
    for key in ("MUSIC_DJ_BACKEND_PORT", "MUSIC_DJ_FRONTEND_PORT", "OPENDJ_LIVE_LOCK_PATH"):
        env.pop(key, None)
    for key in _PROXY_VARS:
        env.pop(key, None)
    if live_lock is not None:
        env["OPENDJ_LIVE_LOCK_PATH"] = str(live_lock)
    return env


def _run_cli(
    argv: list[str],
    env: dict[str, str],
    *,
    timeout: float = 60,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "apps.opendj_cli", *argv],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        env=env,
        check=False,
        timeout=timeout,
    )


def _dead_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _write_lock(path: Path, port: int, **extra: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"pid": 1, "host": "127.0.0.1", "port": port, **extra}
    path.write_text(json.dumps(payload), encoding="utf-8")


def _argv(engine: Engine, *tokens: str) -> list[str]:
    return ["--lock", str(engine.lock_path), *tokens]


def _playing_deck_1(page: PerformancePage) -> None:
    deck = page.mirror["decks"]["1"]
    deck.update(
        stable_id="old-track",
        title="Old Track",
        playing=True,
        audible=True,
        position={"ms": 83_500.0, "bars_beats": "40.1", "phrase": 5},
    )
    page.wait_for_publish_after(page.publishes_started(), "the playing deck 1 mirror")


class _ContractStubHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        self._respond()

    def do_POST(self) -> None:
        self._respond()

    def do_PATCH(self) -> None:
        self._respond()

    def do_DELETE(self) -> None:
        self._respond()

    def _respond(self) -> None:
        prefix = "/api/v1/contract/"
        if not self.path.startswith(prefix):
            self.send_error(404)
            return
        code_text = self.path.removeprefix(prefix).split("?", 1)[0]
        try:
            status = int(code_text)
        except ValueError:
            self.send_error(400)
            return
        body = json.dumps({"ok": True} if status == 200 else {"status": status}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def status_stub(tmp_path: Path) -> Iterator[tuple[int, Path]]:
    # Dependency-only stub: the CLI's status-to-exit mapping runs for real.
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ContractStubHandler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    lock_path = tmp_path / "stub" / ".engine.lock"
    _write_lock(lock_path, port)
    try:
        yield port, lock_path
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_documented_exit_codes_are_all_exercised() -> None:
    """[if] a new EXIT_* constant ships [then] this module asserts it, [else stop]."""
    documented = {
        value
        for name, value in vars(pkg).items()
        if name.startswith("EXIT_") and isinstance(value, int) and name != "EXIT_USAGE"
    }
    assert documented <= _ASSERTED_EXIT_CODES


# ----- exit 2: no engine -----------------------------------------------------


def test_status_exits_no_engine_when_lock_missing(tmp_path: Path) -> None:
    """[if] status with a missing lock [then] exit 2 names the lock file, [else stop]."""
    missing = tmp_path / "absent" / ".engine.lock"
    env = _child_env(tmp_path)
    result = _run_cli(["--lock", str(missing), "status"], env)
    assert result.returncode == EXIT_NO_ENGINE
    assert str(missing) in result.stderr


def test_open_exits_no_engine_when_lock_missing(tmp_path: Path) -> None:
    """[if] open with a missing lock [then] exit 2 names the lock file, [else stop]."""
    missing = tmp_path / "absent" / ".engine.lock"
    env = _child_env(tmp_path)
    result = _run_cli(["--lock", str(missing), "open", "performance"], env)
    assert result.returncode == EXIT_NO_ENGINE
    assert str(missing) in result.stderr


def test_api_exits_no_engine_when_lock_missing(tmp_path: Path) -> None:
    """[if] api with a missing lock [then] exit 2 names the lock file, [else stop]."""
    missing = tmp_path / "absent" / ".engine.lock"
    env = _child_env(tmp_path)
    result = _run_cli(["--lock", str(missing), "api", "GET", "/api/v1/health"], env)
    assert result.returncode == EXIT_NO_ENGINE
    assert str(missing) in result.stderr


def test_api_exits_no_engine_when_lock_port_dead(tmp_path: Path) -> None:
    """[if] api lock names a dead port [then] exit 2 not 1, [else stop]."""
    dead_port = _dead_port()
    lock = tmp_path / ".engine.lock"
    _write_lock(lock, dead_port)
    env = _child_env(tmp_path)
    result = _run_cli(["--lock", str(lock), "api", "GET", "/api/v1/health"], env)
    assert result.returncode == EXIT_NO_ENGINE
    assert str(lock) in result.stderr


def _expected_default_lock(tmp_path: Path) -> Path:
    """Mirror apps/shared/engine_data_dir.py for the dirs _child_env isolates."""
    app_id = "com.opendj.desktop"
    if sys.platform == "darwin":
        data_dir = tmp_path / "home" / "Library" / "Application Support" / app_id
    elif sys.platform == "win32":
        data_dir = tmp_path / "localappdata" / app_id
    elif sys.platform.startswith("linux"):
        data_dir = tmp_path / "xdg" / app_id
    else:
        pytest.skip(f"no engine data-dir rule for platform {sys.platform}")
    return data_dir / ".engine.lock"


def test_state_exits_no_engine_using_default_platform_lock(tmp_path: Path) -> None:
    """[if] state has no lock flag [then] stderr names the platform engine lock, [else stop]."""
    env = _child_env(tmp_path)
    expected = _expected_default_lock(tmp_path)
    result = _run_cli(["state"], env)
    assert result.returncode == EXIT_NO_ENGINE
    assert str(expected) in result.stderr


def test_state_exits_no_engine_when_live_lock_env_missing(tmp_path: Path) -> None:
    """[if] OPENDJ_LIVE_LOCK_PATH is missing [then] exit 2 names that path, [else stop]."""
    missing = tmp_path / "env" / ".engine.lock"
    env = _child_env(tmp_path, live_lock=missing)
    result = _run_cli(["state"], env)
    assert result.returncode == EXIT_NO_ENGINE
    assert str(missing) in result.stderr


# ----- exit 1: failed --------------------------------------------------------


def test_api_bad_method_never_exits_no_engine(tmp_path: Path) -> None:
    """[if] api gets an unknown HTTP method [then] exit 1 never 2, [else stop]."""
    env = _child_env(tmp_path)
    result = _run_cli(["api", "FLY", "/api/v1/health"], env)
    assert result.returncode == EXIT_FAILED
    assert result.returncode != EXIT_NO_ENGINE


def test_unknown_verb_exits_failed_not_no_engine(tmp_path: Path) -> None:
    """[if] argv names an unknown verb [then] exit 1 not 2, [else stop]."""
    env = _child_env(tmp_path)
    result = _run_cli(["frobnicate"], env)
    assert result.returncode == EXIT_FAILED
    assert result.returncode != EXIT_NO_ENGINE


def test_api_http_500_exits_failed(status_stub: tuple[int, Path], tmp_path: Path) -> None:
    """[if] api GET returns 500 [then] exit 1, [else stop]."""
    _port, lock_path = status_stub
    env = _child_env(tmp_path)
    result = _run_cli(
        ["--lock", str(lock_path), "api", "GET", "/api/v1/contract/500"],
        env,
    )
    assert result.returncode == EXIT_FAILED


# ----- bus verbs against the live engine fixture -----------------------------


def test_deck_play_exits_no_page_without_performance_page(engine: Engine, tmp_path: Path) -> None:
    """[if] deck play with no page open [then] exit 3, [else stop]."""
    env = _child_env(tmp_path)
    result = _run_cli(_argv(engine, "deck", "1", "play"), env, timeout=120)
    assert result.returncode == EXIT_NO_PAGE


def test_deck_play_exits_confirmed_when_mirror_moves(engine: Engine, tmp_path: Path) -> None:
    """[if] deck play with a running page [then] exit 0 and confirmed, [else stop]."""
    page = engine.page()
    page.start()
    try:
        env = _child_env(tmp_path)
        result = _run_cli(
            _argv(engine, "--settle", SETTLE_CONFIRM, "deck", "1", "play"),
            env,
            timeout=120,
        )
        assert result.returncode == EXIT_CONFIRMED
        assert "confirmed" in result.stdout
    finally:
        page.stop()


def test_deck_play_exits_unconfirmed_when_mirror_unchanged(engine: Engine, tmp_path: Path) -> None:
    """[if] the page ignores commands [then] exit 4 unconfirmed, [else stop]."""
    page = engine.page()
    page.apply_commands = False
    page.start()
    try:
        env = _child_env(tmp_path)
        result = _run_cli(
            _argv(engine, "--settle", "0.3", "deck", "1", "play"),
            env,
            timeout=120,
        )
        assert result.returncode == EXIT_UNCONFIRMED
    finally:
        page.stop()


def test_deck_cue_exits_timeout_when_page_stops_polling(engine: Engine, tmp_path: Path) -> None:
    """[if] the page stops polling [then] exit 5 timeout, [else stop]."""
    page = engine.page()
    page.start()
    page._running = False
    if page._thread:
        page._thread.join(timeout=5)
    try:
        env = _child_env(tmp_path)
        result = _run_cli(
            _argv(engine, "--timeout", "0.5", "deck", "1", "cue"),
            env,
            timeout=120,
        )
        assert result.returncode == EXIT_TIMEOUT
        assert "did not answer within" in result.stderr
    finally:
        page.stop()


def test_load_onto_playing_deck_exits_blocked(engine: Engine, tmp_path: Path) -> None:
    """[if] load onto a playing deck [then] exit 6 blocked, [else stop]."""
    page = engine.page()
    page.start()
    try:
        _playing_deck_1(page)
        env = _child_env(tmp_path)
        result = _run_cli(_argv(engine, "load", "1", "new-track"), env, timeout=120)
        assert result.returncode == EXIT_BLOCKED
    finally:
        page.stop()


# ----- opendj api status table (stub) ----------------------------------------


@pytest.mark.parametrize(
    ("path_suffix", "expected"),
    [
        ("/api/v1/contract/200", EXIT_OK),
        ("/api/v1/contract/412", EXIT_PRECONDITION),
        ("/api/v1/contract/409", EXIT_CONFLICT),
    ],
)
def test_api_exit_for_http_status_from_stub(
    status_stub: tuple[int, Path],
    tmp_path: Path,
    path_suffix: str,
    expected: int,
) -> None:
    """[if] api GET hits a known status [then] exit matches the table, [else stop]."""
    _port, lock_path = status_stub
    env = _child_env(tmp_path)
    result = _run_cli(
        ["--lock", str(lock_path), "api", "GET", path_suffix],
        env,
    )
    assert result.returncode == expected
    if expected == EXIT_OK:
        json.loads(result.stdout)


def test_api_health_against_live_engine_exits_ok(engine: Engine, tmp_path: Path) -> None:
    """[if] api GET /health on the live engine [then] exit 0 JSON, [else stop]."""
    env = _child_env(tmp_path)
    result = _run_cli(
        _argv(engine, "api", "GET", "/api/v1/health"),
        env,
    )
    assert result.returncode == EXIT_OK
    body = json.loads(result.stdout)
    assert body["status"] == "ok"
    assert body["boot_id"] == "test-boot"


def test_api_cli_imports_canonical_exit_constants() -> None:
    assert "EXIT_USAGE" not in api_cli.__dict__
    assert api_cli.exit_for_status(412) == pkg.EXIT_PRECONDITION
    assert pkg.EXIT_NO_ENGINE == 2
    assert pkg.EXIT_FAILED == 1
    source = inspect.getsource(api_cli)
    assert "EXIT_USAGE = 2" not in source
