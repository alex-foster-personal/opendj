"""``opendj playlist add`` and ``remove``: the CLI twin of ``items:add`` and ``items:remove``.

A stub engine on a real socket records each request and answers with the
routes' documented shapes, so the test sees exactly what the CLI sends.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from apps.opendj_cli import api_cli, playlist_items_cli
from apps.opendj_cli.__main__ import main

ADD_ANSWER = {
    "playlist_id": "42",
    "name": "Warmup",
    "vendor": "opendj",
    "vendor_pl_id": "42",
    "created_at": "2026-11-16T00:00:00Z",
    "updated_at": "2026-11-16T00:00:01Z",
    "forbid_duplicates": False,
    "added": [
        {"item_id": "7", "stable_id": "sidA", "order_key": "a0"},
        {"item_id": "8", "stable_id": "sidB", "order_key": "a1"},
    ],
}
REMOVE_ANSWER = {
    "playlist_id": "42",
    "name": "Warmup",
    "vendor": "opendj",
    "vendor_pl_id": "42",
    "items": ["8"],
    "track_count": 1,
    "created_at": "2026-11-16T00:00:00Z",
    "updated_at": "2026-11-16T00:00:02Z",
}


@dataclass
class StubEngine:
    status: int = 200
    body: dict[str, Any] = field(default_factory=dict)
    requests: list[tuple[str, str, Any]] = field(default_factory=list)


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubEngine]:
    stub = StubEngine()

    class Answer(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            stub.requests.append((self.command, self.path, json.loads(self.rfile.read(length) or b"null")))
            payload = json.dumps(stub.body).encode()
            self.send_response(stub.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(
        playlist_items_cli,
        "resolve_backend_base_url",
        lambda environ=None, lock_path=None: api_cli._BackendTarget(base_url=base_url),
    )
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


@pytest.mark.requirement("AGENT-15467")
def test_add_posts_the_ids_and_position_and_prints_the_answer(
    engine: StubEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] `opendj playlist add 42 sidA sidB --at 0` runs [then] the engine gets one items:add with those ids and position and the verb prints the answer, [else stop]."""
    engine.body = ADD_ANSWER

    assert main(["playlist", "add", "42", "sidA", "sidB", "--at", "0"]) == 0
    assert engine.requests == [
        ("POST", "/api/v1/playlists/42/items:add", {"stable_ids": ["sidA", "sidB"], "position": 0})
    ]
    out = capsys.readouterr().out
    assert "added 2 to Warmup (42)" in out
    assert "7: sidA" in out

    assert main(["--json", "playlist", "add", "42", "sidA", "sidB", "--at", "0"]) == 0
    assert json.loads(capsys.readouterr().out) == ADD_ANSWER


@pytest.mark.requirement("AGENT-15467")
def test_remove_posts_string_item_ids_and_a_bare_remove_sends_nothing(
    engine: StubEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] `opendj playlist remove 42 7 9` runs [then] the engine gets items:remove with string item ids, and remove with no item id exits 2 sending nothing, [else stop]."""
    engine.body = REMOVE_ANSWER

    assert main(["playlist", "remove", "42", "7", "9"]) == 0
    assert engine.requests == [("POST", "/api/v1/playlists/42/items:remove", {"item_ids": ["7", "9"]})]
    capsys.readouterr()

    engine.requests.clear()
    assert main(["playlist", "remove", "42"]) == 2
    assert "usage: opendj playlist add" in capsys.readouterr().err
    assert engine.requests == []


@pytest.mark.requirement("AGENT-15467")
@pytest.mark.parametrize(("status", "code"), [(404, "PLAYLIST_NOT_FOUND"), (413, "BULK_LIMIT_EXCEEDED")])
def test_a_refusal_prints_the_code_and_exits_non_zero(
    engine: StubEngine, capsys: pytest.CaptureFixture[str], status: int, code: str
) -> None:
    """[if] the route answers 404 or 413 with a detail.code [then] the verb exits non-zero printing that code and no traceback, [else stop]."""
    engine.status = status
    engine.body = {"detail": {"code": code, "message": "refused"}}

    assert main(["playlist", "add", "42", "sidA"]) != 0
    err = capsys.readouterr().err
    assert code in err
    assert "Traceback" not in err
