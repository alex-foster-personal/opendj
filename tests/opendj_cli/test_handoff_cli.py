"""``opendj track open-in`` and ``opendj track handoff-apps``: the CLI twin of the hand-off routes.

A stub engine on a real socket records each request and answers with the
route's documented shapes, so the test sees exactly what the CLI sends.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from apps.opendj_cli import api_cli, handoff_cli
from apps.opendj_cli.__main__ import main

APPS = [
    {"app": "rekordbox", "label": "rekordbox", "available": True, "reason": None},
    {"app": "djay", "label": "djay Pro", "available": False, "reason": "djay Pro is not installed"},
]


@dataclass
class StubEngine:
    status: int = 204
    body: dict[str, object] | None = None
    requests: list[tuple[str, str]] = field(default_factory=list)


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubEngine]:
    stub = StubEngine()

    class Answer(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            stub.requests.append((self.command, self.path))
            payload = b"" if stub.body is None else json.dumps(stub.body).encode()
            self.send_response(stub.status)
            if payload:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = _answer
        do_POST = _answer

        def log_message(self, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(
        handoff_cli,
        "resolve_backend_base_url",
        lambda environ=None, lock_path=None: api_cli._BackendTarget(base_url=base_url),
    )
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


@pytest.mark.requirement("AGENT-15459")
def test_open_in_posts_the_route_and_exits_zero(engine: StubEngine) -> None:
    """[if] `opendj track open-in abc123 djay` gets a 204 [then] the engine saw exactly that POST and the verb exits 0, [else stop]."""
    assert main(["track", "open-in", "abc123", "djay"]) == 0

    assert engine.requests == [("POST", "/api/v1/tracks/abc123:open-in?app=djay")]


@pytest.mark.requirement("AGENT-15459")
def test_a_refusal_prints_code_and_message_and_a_bad_app_sends_nothing(
    engine: StubEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the route answers 422 or the app is not rekordbox or djay [then] the verb exits non-zero, naming the refusal or sending nothing, [else stop]."""
    engine.status = 422
    engine.body = {"detail": {"code": "HANDOFF_APP_MISSING", "message": "djay Pro is not installed"}}

    assert main(["track", "open-in", "abc123", "djay"]) != 0
    err = capsys.readouterr().err
    assert "HANDOFF_APP_MISSING" in err
    assert "djay Pro is not installed" in err

    engine.requests.clear()
    assert main(["track", "open-in", "abc123", "serato"]) == 2
    assert engine.requests == []


@pytest.mark.requirement("AGENT-15459")
def test_handoff_apps_prints_the_list_as_json_or_one_line_each(
    engine: StubEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] `opendj track handoff-apps` runs [then] --json prints the apps list unchanged and plain prints one line per app, [else stop]."""
    engine.status = 200
    engine.body = {"apps": APPS}

    assert main(["track", "handoff-apps", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == APPS

    assert main(["track", "handoff-apps"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines == ["rekordbox: available", "djay: unavailable (djay Pro is not installed)"]
    assert engine.requests == [("GET", "/api/v1/handoff/apps")] * 2
