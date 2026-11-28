"""opendj perf_readouts orders: order round-trip timings on the command line (issue #15339).

[if] opendj perf_readouts orders runs [then] the engine receives one GET /api/v1/commands/timings and the summary prints, [else stop].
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

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED
from apps.opendj_cli.__main__ import main

pytestmark = pytest.mark.requirement("AGENT-15771")

TIMINGS = {
    "count": 3,
    "max_orders": 200,
    "total_ms": {"p50": 41.0, "p95": 88.5},
    "claim_ms": {"p50": 12.0, "p95": 30.0},
    "execute_ms": {"p50": 29.0, "p95": 58.5},
    "by_type": {
        "deck.play": {"count": 2, "total_ms": {"p50": 40.0, "p95": 41.0}},
        "mixer.fader": {"count": 1, "total_ms": {"p50": 88.5, "p95": 88.5}},
    },
}
EMPTY = {
    "count": 0,
    "max_orders": 200,
    "total_ms": {"p50": None, "p95": None},
    "claim_ms": {"p50": None, "p95": None},
    "execute_ms": {"p50": None, "p95": None},
    "by_type": {},
}
ROWS = {"rows": [{"key": "fps", "name": "Frame rate", "value": "60 fps", "explainer": "frames per second"}]}


@dataclass
class StubEngine:
    lock: Path
    calls: list[tuple[str, str]] = field(default_factory=list)
    answers: dict[str, Any] = field(default_factory=dict)


@pytest.fixture
def stub(tmp_path: Path) -> Iterator[StubEngine]:
    engine = StubEngine(lock=tmp_path / ".engine.lock")
    engine.answers = {"/api/v1/commands/timings": TIMINGS, "/api/v1/performance/telemetry/readouts": ROWS}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            engine.calls.append((self.command, self.path))
            payload = json.dumps(engine.answers[self.path]).encode()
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


def test_orders_json_prints_the_timings_body_unchanged(stub: StubEngine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] opendj --json perf_readouts orders runs [then] the engine receives exactly one GET /api/v1/commands/timings and stdout is that body unchanged, [else stop]."""
    assert main(["--json", "--lock", str(stub.lock), "perf_readouts", "orders"]) == EXIT_CONFIRMED
    assert stub.calls == [("GET", "/api/v1/commands/timings")]
    assert json.loads(capsys.readouterr().out) == TIMINGS


def test_orders_text_says_none_yet_or_prints_total_and_each_type(
    stub: StubEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] orders runs without --json [then] count 0 prints one no-orders line with no percentile, and with orders it prints the total p50 and p95 and one line per type, [else stop]."""
    stub.answers["/api/v1/commands/timings"] = EMPTY
    assert main(["--lock", str(stub.lock), "perf_readouts", "orders"]) == EXIT_CONFIRMED
    empty = capsys.readouterr().out.strip().splitlines()
    assert len(empty) == 1 and "no orders timed yet" in empty[0]
    assert "p50" not in empty[0] and "p95" not in empty[0]
    stub.answers["/api/v1/commands/timings"] = TIMINGS
    assert main(["--lock", str(stub.lock), "perf_readouts", "orders"]) == EXIT_CONFIRMED
    lines = capsys.readouterr().out.strip().splitlines()
    assert "p50 41.0 ms" in lines[0] and "p95 88.5 ms" in lines[0]
    assert len(lines) == 3
    assert "deck.play" in lines[1] and "mixer.fader" in lines[2]


def test_no_argument_or_an_unknown_one_behaves_as_before(stub: StubEngine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] opendj perf_readouts runs with no argument or an unknown one [then] it prints the card rows or the usage refusal as before, [else stop]."""
    assert main(["--lock", str(stub.lock), "perf_readouts"]) == EXIT_CONFIRMED
    assert stub.calls == [("GET", "/api/v1/performance/telemetry/readouts")]
    assert "Frame rate: 60 fps -- frames per second" in capsys.readouterr().out
    stub.calls.clear()
    assert main(["--lock", str(stub.lock), "perf_readouts", "bogus"]) == EXIT_FAILED
    assert "perf_readouts takes no arguments, got 'bogus'" in capsys.readouterr().err
    assert stub.calls == []
