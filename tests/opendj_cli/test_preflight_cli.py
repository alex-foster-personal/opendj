"""opendj preflight: the boot gate re-checked from a terminal (issue #15638).

[if] opendj preflight runs against a passing gate [then] the engine receives one GET /api/v1/preflight and the verb exits 0, [else stop].
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_NO_ENGINE
from apps.opendj_cli.__main__ import main

pytestmark = pytest.mark.requirement("PREFLIGHT-16055")

PASSING = {
    "status": "pass",
    "advisories": 1,
    "checks": [
        {
            "id": "database",
            "label": "Library database",
            "status": "pass",
            "detail": "opened",
            "remediation": None,
            "severity": "blocking",
        },
        {
            "id": "ffmpeg",
            "label": "ffmpeg on PATH",
            "status": "fail",
            "detail": "not found",
            "remediation": "Install ffmpeg to analyse new files.",
            "severity": "advisory",
        },
    ],
}
FAILING = {
    "status": "fail",
    "advisories": 0,
    "checks": [
        {
            "id": "audio-access",
            "label": "Audio files readable",
            "status": "fail",
            "detail": "0 of 5 sampled tracks readable",
            "remediation": "Reconnect the drive that holds your music, then re-check.",
            "severity": "blocking",
        }
    ],
}


@dataclass
class StubEngine:
    lock: Path
    answer: dict[str, Any]
    calls: list[tuple[str, str]] = field(default_factory=list)


@pytest.fixture
def stub(tmp_path: Path) -> Iterator[StubEngine]:
    engine = StubEngine(lock=tmp_path / ".engine.lock", answer=PASSING)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            engine.calls.append((self.command, self.path))
            payload = json.dumps(engine.answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    engine.lock.write_text(json.dumps({"host": "127.0.0.1", "port": server.server_address[1]}), encoding="utf-8")
    try:
        yield engine
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_passing_gate_prints_each_check_and_exits_zero(stub: StubEngine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] opendj preflight runs against a stub answering pass with one advisory row [then] one GET /api/v1/preflight, one line per check with its status, exit 0, [else stop]."""
    assert main(["--lock", str(stub.lock), "preflight"]) == EXIT_CONFIRMED
    assert stub.calls == [("GET", "/api/v1/preflight")]
    lines = capsys.readouterr().out.splitlines()
    database = [line for line in lines if "database" in line]
    ffmpeg = [line for line in lines if "ffmpeg (" in line]
    assert len(database) == 1 and database[0].startswith("pass")
    assert len(ffmpeg) == 1 and ffmpeg[0].startswith("fail") and "advisory" in ffmpeg[0]


def test_failing_gate_prints_remediation_and_json_is_the_body(
    stub: StubEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the stub answers fail with a blocking audio-access row [then] the remediation prints and the exit is non-zero, and --json prints the body unchanged, [else stop]."""
    stub.answer = FAILING
    assert main(["--lock", str(stub.lock), "preflight"]) != EXIT_CONFIRMED
    out = capsys.readouterr().out
    assert "audio-access" in out
    assert "Reconnect the drive that holds your music, then re-check." in out
    assert main(["--json", "--lock", str(stub.lock), "preflight"]) != EXIT_CONFIRMED
    assert json.loads(capsys.readouterr().out) == FAILING
    assert stub.calls == [("GET", "/api/v1/preflight")] * 2


def test_no_engine_prints_the_engine_not_running_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] no engine is running [then] the verb prints the engine-not-running line and exits with the no-engine code, never a traceback, [else stop]."""
    assert main(["--lock", str(tmp_path / "missing.lock"), "preflight"]) == EXIT_NO_ENGINE
    captured = capsys.readouterr()
    assert captured.err.startswith("opendj: ")
    assert "Traceback" not in captured.err + captured.out
    assert main(["--json", "--lock", str(tmp_path / "missing.lock"), "preflight"]) == EXIT_NO_ENGINE
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "engine_not_running"
