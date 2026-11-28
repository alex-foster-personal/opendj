"""opendj dj pairing: list, add and remove over /api/v1/pairings (issue #15303).

[if] an opendj dj pairing verb runs [then] the engine receives its one /api/v1/pairings call and a refusal prints the route's code, [else stop].
"""

from __future__ import annotations

import functools
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.opendj_cli import EXIT_CONFIRMED, dj_cli, dj_pairing_cli
from apps.opendj_cli.origin import EngineOrigin

pytestmark = pytest.mark.requirement("AUTODJ-15540")

ORIGIN = EngineOrigin(host="testserver", port=80, lock_path=Path("unused.lock"), pid=None, role=None, boot_id=None)
ROW = {
    "pairing_id": "p-1",
    "from_stable_id": "sidA",
    "to_stable_id": "sidB",
    "direction": "<->",
    "source": "manual",
    "notes": None,
    "snapshot": None,
    "created_at": "2026-11-16T22:00:00.000000Z",
    "updated_at": "2026-11-16T22:00:00.000000Z",
}


class Recorder:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answer: tuple[int, Any] = (200, ROW)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status, body = self.answer
        return httpx.Response(status) if body is None else httpx.Response(status, json=body)


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Recorder]:
    recorder = Recorder()
    monkeypatch.setattr(dj_pairing_cli, "resolve_verified_origin", lambda _lock: ORIGIN)
    monkeypatch.setattr(
        dj_pairing_cli,
        "DjPairingService",
        functools.partial(dj_pairing_cli.DjPairingService, transport=httpx.MockTransport(recorder)),
    )
    yield recorder


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, Any]:
    code = dj_cli.run(["pairing", *argv], lock=None)
    return code, json.loads(capsys.readouterr().out)


def test_add_both_ways_posts_a_loose_manual_pairing(engine: Recorder, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] opendj dj pairing add sidA sidB --both-ways runs [then] the engine gets one POST /api/v1/pairings with a two-way manual body and no snapshot, and the verb prints the created row, [else stop]."""
    engine.answer = (201, ROW)
    code, printed = _run(["add", "sidA", "sidB", "--both-ways"], capsys)
    assert code == EXIT_CONFIRMED
    assert [(r.method, r.url.path) for r in engine.requests] == [("POST", "/api/v1/pairings")]
    assert json.loads(engine.requests[0].content) == {
        "from_stable_id": "sidA",
        "to_stable_id": "sidB",
        "direction": "<->",
        "source": "manual",
    }
    assert printed == ROW


def test_remove_sends_the_etag_as_if_match_and_needs_one(engine: Recorder, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] opendj dj pairing remove p-1 --etag W/"3" runs [then] the engine gets DELETE /api/v1/pairings/p-1 with If-Match W/"3", and remove without --etag exits 2 sending nothing, [else stop]."""
    engine.answer = (204, None)
    code, _printed = _run(["remove", "p-1", "--etag", 'W/"3"'], capsys)
    assert code == EXIT_CONFIRMED
    assert [(r.method, r.url.path, r.headers.get("If-Match")) for r in engine.requests] == [
        ("DELETE", "/api/v1/pairings/p-1", 'W/"3"')
    ]
    engine.requests.clear()
    code, printed = _run(["remove", "p-1"], capsys)
    assert code == 2
    assert printed["error"] == "usage"
    assert engine.requests == []


def test_list_from_filters_and_prints_the_list_unchanged(engine: Recorder, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] opendj dj pairing list --from sidA --json runs [then] the engine gets GET /api/v1/pairings?from_stable_id=sidA and the verb prints the list unchanged, [else stop]."""
    engine.answer = (200, [ROW])
    code, printed = _run(["list", "--from", "sidA", "--json"], capsys)
    assert code == EXIT_CONFIRMED
    assert [(r.method, str(r.url)) for r in engine.requests] == [
        ("GET", "http://testserver/api/v1/pairings?from_stable_id=sidA")
    ]
    assert printed == [ROW]


@pytest.mark.parametrize("status", [409, 412])
def test_a_stale_etag_refusal_exits_non_zero_with_the_route_code(
    engine: Recorder, capsys: pytest.CaptureFixture[str], status: int
) -> None:
    """[if] remove meets a stale-etag refusal (409 or 412) [then] the verb exits non-zero printing the route's code, never a traceback, [else stop]."""
    engine.answer = (status, {"error": "etag_mismatch", "message": "the pairing changed"})
    code, printed = _run(["remove", "p-1", "--etag", 'W/"2"'], capsys)
    assert code != EXIT_CONFIRMED
    assert printed["error"] == "etag_mismatch"
    assert printed["status_code"] == status
