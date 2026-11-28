"""Issue #15238 / STEM-43: cache-status, cache-enforce and cache-settings CLI verbs.

[if] stems cache CLI verbs run [then] they call the engine routes and honor exit codes, [else stop].
"""

from __future__ import annotations

import json
import os
import socket
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from apps.stems.cli import main

pytestmark = pytest.mark.requirement("STEM-43")


@dataclass
class StubEngine:
    status_state: str = "healthy"
    last_method: str = ""
    last_path: str = ""
    last_body: dict[str, Any] | None = None
    calls: list[tuple[str, str]] = field(default_factory=list)


@pytest.fixture
def stub_engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[StubEngine, str]]:
    engine = StubEngine()

    class Handler(BaseHTTPRequestHandler):
        def _read_json_body(self) -> dict[str, Any] | None:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return None
            raw = self.rfile.read(length)
            parsed = json.loads(raw.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise TypeError("expected JSON object")
            return parsed

        def do_GET(self) -> None:
            engine.calls.append((self.command, self.path))
            engine.last_method = self.command
            engine.last_path = self.path
            engine.last_body = None
            if self.path == "/api/v1/stems/cache/status":
                body = {"state": engine.status_state, "free_bytes": 1, "floor_bytes": 0}
            elif self.path == "/api/v1/stems/cache/settings":
                body = {"floor_gib": 10.0, "auto_evict": False}
            else:
                self.send_error(404)
                return
            payload = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self) -> None:
            engine.calls.append((self.command, self.path))
            engine.last_method = self.command
            engine.last_path = self.path
            engine.last_body = self._read_json_body()
            if self.path != "/api/v1/stems/cache/enforce":
                self.send_error(404)
                return
            body = {"dry_run": True, "removed_count": 0, "removed_bytes": 0}
            payload = json.dumps(body).encode()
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
    base = f"http://127.0.0.1:{server.server_address[1]}"
    prev = os.environ.get("MDT_ENGINE_URL")
    os.environ["MDT_ENGINE_URL"] = base
    try:
        yield engine, base
    finally:
        if prev is None:
            os.environ.pop("MDT_ENGINE_URL", None)
        else:
            os.environ["MDT_ENGINE_URL"] = prev
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_cache_status_fail_on_low_disk_exits_three_and_prints_json(
    stub_engine: tuple[StubEngine, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] status is low_disk and --fail-on-low-disk [then] exit 3 with JSON, [else stop]."""
    engine, _base = stub_engine
    engine.status_state = "low_disk"
    rc = main(["cache-status", "--fail-on-low-disk"])
    captured = capsys.readouterr()
    assert rc == 3
    doc = json.loads(captured.out)
    assert doc["state"] == "low_disk"


def test_cache_status_healthy_exits_zero(stub_engine: tuple[StubEngine, str]) -> None:
    """[if] status is healthy and --fail-on-low-disk [then] exit 0, [else stop]."""
    engine, _base = stub_engine
    engine.status_state = "healthy"
    assert main(["cache-status", "--fail-on-low-disk"]) == 0


def test_cache_enforce_dry_run_posts_exact_body_and_prints_plan(
    stub_engine: tuple[StubEngine, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] cache-enforce --dry-run runs [then] POST body is dry_run true only, [else stop]."""
    engine, _base = stub_engine
    rc = main(["cache-enforce", "--dry-run"])
    captured = capsys.readouterr()
    assert rc == 0
    assert engine.last_method == "POST"
    assert engine.last_path == "/api/v1/stems/cache/enforce"
    assert engine.last_body == {"dry_run": True}
    json.loads(captured.out)


@pytest.mark.parametrize(
    "argv",
    [["cache-status"], ["cache-enforce", "--dry-run"], ["cache-settings"]],
)
def test_unreachable_engine_exits_nonzero_names_url_and_touches_no_data_dir(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    argv: list[str],
) -> None:
    """[if] no engine listens [then] exit non-zero naming URL and no data dir use, [else stop]."""
    data_dir = tmp_path / "unused-data"
    assert not data_dir.exists()
    assert list(tmp_path.iterdir()) == []
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        dead = f"http://127.0.0.1:{probe.getsockname()[1]}"
    monkeypatch.setenv("MDT_ENGINE_URL", dead)
    rc = main(argv)
    captured = capsys.readouterr()
    assert rc != 0
    combined = captured.out + captured.err
    assert dead in combined
    assert not data_dir.exists()
    assert list(tmp_path.iterdir()) == []
