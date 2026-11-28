"""``opendj session rescue``: the CLI twin of ``GET /api/v1/rescue/snapshots``.

A stub engine on a real socket records each request and answers with the
route's documented body, so the test sees exactly what the CLI sends.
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

from apps.opendj_cli import EXIT_NO_ENGINE, api_cli, session_cli
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.origin import EngineNotRunning

SNAPSHOTS = {
    "snapshots": [
        {"id": "r-2", "captured_at_ms": 1763337600000, "age_ms": 90_000, "deck_count_loaded": 2, "playlist_id": None},
        {
            "id": "r-1",
            "captured_at_ms": 1763330400000,
            "age_ms": 7_290_000,
            "deck_count_loaded": 1,
            "playlist_id": "p9",
        },
    ]
}
PLAYED = {
    "session_id": "s-1",
    "started_at_ms": 1763330400000,
    "last_activity_ms": 1763337600000,
    "idle_ms": 0,
    "expired": False,
    "expiry_ms": 43_200_000,
    "count": 1,
    "played_ids": ["sidA"],
    "played": [{"stable_id": "sidA", "at_ms": 1763337600000}],
}


@dataclass
class StubEngine:
    body: Any = field(default_factory=lambda: SNAPSHOTS)
    requests: list[tuple[str, str]] = field(default_factory=list)


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubEngine]:
    stub = StubEngine()

    class Answer(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            stub.requests.append((self.command, self.path))
            payload = json.dumps(stub.body).encode()
            self.send_response(200)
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
        session_cli,
        "resolve_backend_base_url",
        lambda environ=None, lock_path=None: api_cli._BackendTarget(base_url=base_url),
    )
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


@pytest.mark.requirement("AGENT-15793")
def test_json_prints_the_snapshots_body_unchanged(engine: StubEngine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] `opendj --json session rescue` runs [then] the engine gets exactly one GET rescue/snapshots and stdout is that body unchanged, [else stop]."""
    assert main(["--json", "session", "rescue"]) == 0

    assert engine.requests == [("GET", "/api/v1/rescue/snapshots")]
    assert json.loads(capsys.readouterr().out) == SNAPSHOTS


@pytest.mark.requirement("AGENT-15793")
def test_text_prints_one_line_per_snapshot_or_none(engine: StubEngine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] `opendj session rescue` runs without --json [then] it prints one line per snapshot with id, age and loaded decks, or one line saying there are none, [else stop]."""
    assert main(["session", "rescue"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "r-2: captured 1 min ago, decks loaded: 2",
        "r-1: captured 2 h ago, decks loaded: 1",
    ]

    engine.body = {"snapshots": []}
    assert main(["session", "rescue"]) == 0
    assert capsys.readouterr().out.splitlines() == ["no rescue snapshots"]


@pytest.mark.requirement("AGENT-15793")
def test_no_engine_exits_no_engine_and_the_other_verbs_are_unchanged(
    engine: StubEngine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the engine is not running [then] rescue exits EXIT_NO_ENGINE, and played, resume and new behave as before, [else stop]."""
    engine.body = PLAYED
    assert main(["session", "played"]) == 0
    assert main(["session", "resume"]) == 0
    assert main(["session", "new"]) == 0
    assert engine.requests == [
        ("GET", "/api/v1/session/played"),
        ("POST", "/api/v1/session/resume"),
        ("POST", "/api/v1/session/new"),
    ]
    assert capsys.readouterr().out.splitlines()[:2] == [session_cli.text_summary(PLAYED).splitlines()[0], "sidA"]

    def no_engine(environ: object = None, lock_path: object = None) -> None:
        raise EngineNotRunning("the engine is not running", Path("/nonexistent/.engine.lock"))

    monkeypatch.setattr(session_cli, "resolve_backend_base_url", no_engine)
    assert main(["session", "rescue"]) == EXIT_NO_ENGINE
