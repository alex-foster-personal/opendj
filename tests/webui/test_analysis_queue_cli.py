"""analysis_queue_cli: the analysis queue routes from a terminal (issue #15313).

[if] an analysis_queue_cli verb runs [then] the engine receives its one analysis-queue route call and a refusal or a dead engine exits non-zero, [else stop].
"""

from __future__ import annotations

import json
import socket
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from apps.webui import analysis_queue_cli

pytestmark = pytest.mark.requirement("NATIVE-15569")

ORDER = {"stable_id": "sidA", "kind": "key", "phase": "queued"}


@dataclass
class StubEngine:
    base_url: str = ""
    calls: list[tuple[str, str]] = field(default_factory=list)
    answer: tuple[int, Any] = (202, ORDER)


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubEngine]:
    engine = StubEngine()

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            engine.calls.append((self.command, self.path))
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
    monkeypatch.setattr(analysis_queue_cli, "_backend_base_url", lambda: engine.base_url)
    try:
        yield engine
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_order_posts_one_track_kind_and_prints_the_order(stub: StubEngine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] order --stable-id sidA --kind key runs [then] the engine gets one POST orders/sidA/key, the order prints as JSON and the exit is 0, [else stop]."""
    assert analysis_queue_cli.main(["order", "--stable-id", "sidA", "--kind", "key"]) == 0
    assert stub.calls == [("POST", "/api/v1/analysis-queue/orders/sidA/key")]
    assert json.loads(capsys.readouterr().out) == ORDER


def test_a_422_prints_the_detail_and_a_missing_kind_sends_nothing(
    stub: StubEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the engine answers 422 for the kind [then] the CLI prints the route's detail and exits 1, and order without --kind exits 2 sending nothing, [else stop]."""
    stub.answer = (422, {"detail": "analysis kind cannot be ordered: 'mood'"})
    assert analysis_queue_cli.main(["order", "--stable-id", "sidA", "--kind", "mood"]) == 1
    assert "analysis kind cannot be ordered" in capsys.readouterr().out
    stub.calls.clear()
    with pytest.raises(SystemExit) as usage:
        analysis_queue_cli.main(["order", "--stable-id", "sidA"])
    assert usage.value.code == 2
    assert stub.calls == []


@pytest.mark.parametrize(
    "argv",
    [["queue"], ["run"], ["order", "--stable-id", "sidA", "--kind", "key"], ["orders", "--stable-id", "sidA"]],
)
def test_no_engine_exits_non_zero_with_one_line_naming_the_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    """[if] no engine answers at the resolved base URL [then] every verb exits non-zero with one line naming that URL, never a traceback, [else stop]."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        dead = f"http://127.0.0.1:{probe.getsockname()[1]}"
    monkeypatch.setattr(analysis_queue_cli, "_backend_base_url", lambda: dead)
    assert analysis_queue_cli.main(argv) != 0
    captured = capsys.readouterr()
    lines = captured.err.strip().splitlines()
    assert len(lines) == 1 and dead in lines[0]
    assert "Traceback" not in captured.err
