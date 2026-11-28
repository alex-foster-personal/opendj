"""opendj remote speaker: one route call per verb against a stub engine (issue #15244).

[if] an opendj remote speaker verb runs [then] the stub engine receives exactly its one remote-speaker route call, [else stop].
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any

import pytest

from apps.opendj_cli import EXIT_CONFIRMED, remote_cli, remote_speaker_cli

pytestmark = pytest.mark.requirement("REMOTE-SPK-15461")

SPEAKER = {"status": "listening", "code": "123456", "address": "192.168.1.10", "port": 47801}


@dataclass
class StubEngine:
    base_url: str = ""
    calls: list[tuple[str, str, Any]] = field(default_factory=list)
    answer: tuple[int, Any] = (200, SPEAKER)


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubEngine]:
    engine = StubEngine()

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            engine.calls.append((self.command, self.path, json.loads(raw) if raw else None))
            status, body = engine.answer
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = _answer

        def log_message(self, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    engine.base_url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(
        remote_speaker_cli, "resolve_backend_base_url", lambda **_kw: SimpleNamespace(base_url=engine.base_url)
    )
    try:
        yield engine
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_speaker_start_posts_the_port_and_prints_the_state(
    stub: StubEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] opendj remote speaker start --port 0 runs [then] the stub gets one POST speaker/start with port 0 and the verb prints the answered state, [else stop]."""
    assert remote_cli.run(["speaker", "start", "--port", "0"], as_json=True) == EXIT_CONFIRMED
    assert stub.calls == [("POST", "/api/v1/performance/remote-speaker/speaker/start", {"port": 0})]
    assert json.loads(capsys.readouterr().out) == SPEAKER
    assert remote_cli.run(["speaker", "start", "--port", "0"], as_json=False) == EXIT_CONFIRMED
    text = capsys.readouterr().out
    assert "remote-speaker: listening" in text
    assert "123456" in text


def test_send_posts_address_and_code_and_a_bad_address_sends_nothing(
    stub: StubEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] opendj remote speaker send runs [then] the stub gets POST link with address and code, and a malformed address exits 2 with usage and sends nothing, [else stop]."""
    stub.answer = (200, {"status": "linked", "address": "192.168.1.20:47800"})
    assert remote_cli.run(["speaker", "send", "192.168.1.20:47800", "123456"]) == EXIT_CONFIRMED
    assert stub.calls == [
        ("POST", "/api/v1/performance/remote-speaker/link", {"address": "192.168.1.20:47800", "code": "123456"})
    ]
    capsys.readouterr()
    stub.calls.clear()
    assert remote_cli.run(["speaker", "send", "not-an-address", "123456"]) == 2
    assert "usage: opendj remote speaker" in capsys.readouterr().err
    assert stub.calls == []


@pytest.mark.parametrize("status", [403, 409])
def test_a_refusal_prints_its_code_and_message_without_a_traceback(
    stub: StubEngine, capsys: pytest.CaptureFixture[str], status: int
) -> None:
    """[if] the route answers 403 or 409 with a detail.code [then] the verb exits non-zero and prints that code and message, never a traceback, [else stop]."""
    stub.answer = (status, {"detail": {"code": "REMOTE_SPEAKER_REFUSED", "message": "the page said no"}})
    code = remote_cli.run(["speaker", "stop"])
    assert code != EXIT_CONFIRMED
    err = capsys.readouterr().err
    assert "REMOTE_SPEAKER_REFUSED" in err
    assert "the page said no" in err
    assert "Traceback" not in err
