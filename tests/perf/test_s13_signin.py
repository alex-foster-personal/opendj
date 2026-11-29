"""Tests for the S13 Google sign-in storageState helper (issue #2113).

[if] S13 sign-in has no flags, OAuth, or engine [then] it exits, writes no out file, [else stop].
"""

from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest
import uvicorn

from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend
from scripts.perf import s13_signin

pytestmark = pytest.mark.requirement("PERF-CAPTURE-02")

_REPO = Path(__file__).resolve().parents[2]
_OAUTH_ENV = (
    "OPENDJ_GOOGLE_OAUTH_CLIENT_ID",
    "OPENDJ_GOOGLE_OAUTH_CLIENT_SECRET",
    "GOOGLE_OAUTH_CLIENT_ID",
    "GOOGLE_OAUTH_CLIENT_SECRET",
)
_FRONTEND_NODE_MODULES = _REPO / "apps" / "webui" / "frontend" / "node_modules"
_needs_frontend_deps = pytest.mark.skipif(
    not _FRONTEND_NODE_MODULES.is_dir(), reason="frontend node_modules not installed"
)


def _closed_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _start_webui_server(
    monkeypatch: pytest.MonkeyPatch,
    *,
    oauth_configured: bool,
) -> tuple[str, uvicorn.Server, threading.Thread]:
    if oauth_configured:
        monkeypatch.setenv("OPENDJ_GOOGLE_OAUTH_CLIENT_ID", "test-client-id")
        monkeypatch.setenv("OPENDJ_GOOGLE_OAUTH_CLIENT_SECRET", "test-client-secret")
    else:
        for name in _OAUTH_ENV:
            monkeypatch.delenv(name, raising=False)

    app = create_app(
        backend=InMemoryBackend(),
        bind_host="127.0.0.1",
        state_db_path=str(_REPO / "data" / "state" / "state.db"),
        mount_frontend=False,
        auto_analyze=False,
        lyric_index=False,
    )
    port = _closed_local_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15.0
    while not server.started and time.time() < deadline:
        time.sleep(0.02)
    if not server.started:
        raise RuntimeError("the test webui server did not start within 15s")
    return f"http://127.0.0.1:{port}", server, thread


def _stop_webui_server(server: uvicorn.Server, thread: threading.Thread) -> None:
    server.should_exit = True
    thread.join(timeout=10.0)


@pytest.mark.requirement("PERF-UI-03")
def test_request_order_log_writes_ordered_events(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] --request-order-log is set [then] ordered JSON is written, [else stop]."""
    origin, server, thread = _start_webui_server(monkeypatch, oauth_configured=False)
    log_path = tmp_path / "request-order.json"
    fake_events = [
        {"event": "engine_origin_resolved", "at": "2026-09-14T20:00:00+00:00"},
        {"event": "ui_prefs_get", "at": "2026-09-14T20:00:00.100000+00:00"},
        {"event": "tracks_get", "at": "2026-09-14T20:00:00.200000+00:00"},
        {"event": "brand_launch_visible", "at": "2026-09-14T20:00:00.500000+00:00"},
    ]

    def _fake_record(frontend: str, out: Path) -> int:
        out.write_text(json.dumps(fake_events), encoding="utf-8")
        return 0

    monkeypatch.setattr(s13_signin, "record_request_order", _fake_record)
    try:
        code = s13_signin.main(
            [
                "--frontend",
                origin,
                "--request-order-log",
                str(log_path),
            ]
        )
    finally:
        _stop_webui_server(server, thread)

    assert code == 0
    payload = json.loads(log_path.read_text(encoding="utf-8"))
    assert [item["event"] for item in payload] == [
        "engine_origin_resolved",
        "ui_prefs_get",
        "tracks_get",
        "brand_launch_visible",
    ]


@pytest.mark.requirement("PERF-UI-03")
def test_request_order_log_fails_when_tracks_after_animation(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] tracks GET starts after BrandLaunch [then] record_request_order exits non-zero."""
    origin, server, thread = _start_webui_server(monkeypatch, oauth_configured=False)
    log_path = tmp_path / "request-order.json"

    def _late_record(_frontend: str, out: Path) -> int:
        out.write_text("[]", encoding="utf-8")
        return 2

    monkeypatch.setattr(s13_signin, "record_request_order", _late_record)
    try:
        code = s13_signin.main(
            [
                "--frontend",
                origin,
                "--request-order-log",
                str(log_path),
            ]
        )
    finally:
        _stop_webui_server(server, thread)

    assert code == 2


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--frontend", "http://127.0.0.1:8686"],
        ["--out", "/tmp/x.json"],
    ],
)
def test_missing_required_flags_refuse(argv: list[str]) -> None:
    """[if] --frontend or --out is missing [then] argparse refuses, [else stop]."""
    proc = subprocess.run(
        [sys.executable, "-m", "scripts.perf.s13_signin", *argv],
        cwd=_REPO,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    combined = proc.stderr + proc.stdout
    assert "--frontend" in combined
    assert "--out" in combined


def test_unreachable_engine_exits_before_browser(tmp_path: Path) -> None:
    """[if] the engine is unreachable [then] it exits non-zero before a browser, [else stop]."""
    port = _closed_local_port()
    out = tmp_path / "state.json"
    called = {"launch": False}

    def _fail_launch(**kwargs: object) -> int:
        called["launch"] = True
        return 0

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(s13_signin, "launch_browser", _fail_launch)
    try:
        code = s13_signin.main(
            [
                "--frontend",
                f"http://127.0.0.1:{port}",
                "--out",
                str(out),
            ]
        )
    finally:
        monkeypatch.undo()

    assert code != 0
    assert called["launch"] is False
    assert not out.exists()


def test_oauth_unconfigured_exits_before_browser(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] OAuth is unconfigured [then] both env vars are named, no browser, [else stop]."""
    origin, server, thread = _start_webui_server(monkeypatch, oauth_configured=False)
    out = tmp_path / "state.json"
    called = {"launch": False}

    def _fail_launch(**kwargs: object) -> int:
        called["launch"] = True
        return 0

    monkeypatch.setattr(s13_signin, "launch_browser", _fail_launch)
    stderr = io.StringIO()
    try:
        with redirect_stderr(stderr):
            code = s13_signin.main(["--frontend", origin, "--out", str(out)])
    finally:
        _stop_webui_server(server, thread)

    assert code != 0
    assert called["launch"] is False
    assert not out.exists()
    err = stderr.getvalue()
    assert "OPENDJ_GOOGLE_OAUTH_CLIENT_ID" in err
    assert "OPENDJ_GOOGLE_OAUTH_CLIENT_SECRET" in err


@_needs_frontend_deps
def test_timeout_leaves_no_out_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] the wait times out [then] it exits non-zero, --out does not exist, [else stop]."""
    origin, server, thread = _start_webui_server(monkeypatch, oauth_configured=True)
    out = tmp_path / "state.json"
    monkeypatch.setenv("OPENDJ_S13_SIGNIN_HEADLESS", "1")
    try:
        code = s13_signin.main(
            [
                "--frontend",
                origin,
                "--out",
                str(out),
                "--timeout-s",
                "2",
            ]
        )
    finally:
        _stop_webui_server(server, thread)

    assert code != 0
    assert not out.exists()


@_needs_frontend_deps
def test_timeout_preserves_preexisting_out_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] the wait times out, --out existed already [then] the file is unchanged, [else stop]."""
    origin, server, thread = _start_webui_server(monkeypatch, oauth_configured=True)
    out = tmp_path / "state.json"
    prior = json.dumps({"cookies": [{"name": "keep", "value": "x"}], "origins": []})
    out.write_text(prior, encoding="utf-8")
    monkeypatch.setenv("OPENDJ_S13_SIGNIN_HEADLESS", "1")
    try:
        code = s13_signin.main(
            [
                "--frontend",
                origin,
                "--out",
                str(out),
                "--timeout-s",
                "2",
            ]
        )
    finally:
        _stop_webui_server(server, thread)

    assert code != 0
    assert out.read_text(encoding="utf-8") == prior


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        return stat.read_text().rsplit(")", 1)[1].split()[0] != "Z"
    return True


_HUNG_PARENT = """
import subprocess, sys, time
from pathlib import Path
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
Path(sys.argv[1]).write_text(str(child.pid))
time.sleep(60)
"""


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_launch_browser_returns_124_and_kills_group_when_child_hangs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """[if] the child sleeps past timeout_s + LAUNCH_MARGIN_S [then] launch_browser returns 124, no group process survives, [else stop]."""
    pid_file = tmp_path / "grandchild.pid"
    fake_command = [sys.executable, "-c", _HUNG_PARENT, str(pid_file)]
    monkeypatch.setattr(s13_signin, "_browser_command", lambda **_: fake_command)
    monkeypatch.setattr(s13_signin, "LAUNCH_MARGIN_S", 1)
    out = tmp_path / "s.json"

    started = time.monotonic()
    code = s13_signin.launch_browser(frontend="http://127.0.0.1:1", out=out, timeout_s=1)
    elapsed = time.monotonic() - started

    assert code == 124
    assert elapsed < 15
    grandchild = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    while _pid_alive(grandchild) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _pid_alive(grandchild)
    assert not out.exists()


def test_launch_browser_returns_child_exit_code(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] the child exits on its own [then] launch_browser returns its exit code, [else stop]."""
    fake_command = [sys.executable, "-c", "import sys; sys.exit(7)"]
    monkeypatch.setattr(s13_signin, "_browser_command", lambda **_: fake_command)

    code = s13_signin.launch_browser(frontend="http://127.0.0.1:1", out=tmp_path / "s.json", timeout_s=1)

    assert code == 7


def test_finalize_storage_state_is_mode_600_and_value_free(tmp_path: Path) -> None:
    """[if] a session is saved [then] the file is mode 600, no cookie in stdout, [else stop]."""
    out = tmp_path / "google-storage-state.json"
    secret = "secret-cookie-value-do-not-print"
    out.write_text(
        json.dumps(
            {
                "cookies": [
                    {
                        "name": "opendj_session",
                        "value": secret,
                        "domain": "127.0.0.1",
                        "path": "/",
                    }
                ],
                "origins": [{"origin": "http://127.0.0.1:8686", "localStorage": []}],
            }
        ),
        encoding="utf-8",
    )
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = s13_signin.finalize_storage_state(out)

    assert code == 0
    assert out.stat().st_mode & 0o777 == 0o600
    out_text = stdout.getvalue()
    assert str(out) in out_text
    assert "1 cookies" in out_text
    assert "1 origins" in out_text
    assert secret not in out_text
    assert secret not in stderr.getvalue()
