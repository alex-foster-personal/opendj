"""opendj dj reorder and score-order over the PLAY IT routes (issue #15708).

[if] opendj dj reorder or score-order runs [then] the engine gets exactly its PLAY IT calls and a 412 is not retried, [else stop].
"""

from __future__ import annotations

import functools
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, dj_cli, dj_reorder_cli
from apps.opendj_cli.origin import EngineOrigin

pytestmark = pytest.mark.requirement("PLAY-02")

ORIGIN = EngineOrigin(host="testserver", port=80, lock_path=Path("unused.lock"), pid=None, role=None, boot_id=None)
SOLVE_PATH = "/api/v1/play-it/P/solve"
SCORE_PATH = "/api/v1/play-it/P/score"
DETAIL_PATH = "/api/v1/playlists/P"
SAVE_PATH = DETAIL_PATH + "/items:save-order"
SOLVE = {
    "playlist_id": "P",
    "etag": '"solve-version"',
    "previous_order": ["a", "b"],
    "proposed_order": ["b", "a"],
    "unchanged": False,
    "steps": [{"from_id": "b", "to_id": "a", "cost": 0.25, "terms": {"bpm": 0.1, "key": 0.15}}],
    "constraints_unmet": [],
    "solve_ms": 2.5,
    "unscored_edges": 0,
}
DETAIL = {"playlist_id": "P", "tracks": [{"stable_id": "a", "item_id": "m-a"}, {"stable_id": "b", "item_id": "m-b"}]}
SAVED = {"playlist_id": "P", "items": ["m-b", "m-a"], "track_count": 2}
SCORE = {
    "etag": '"solve-version"',
    "order": ["a", "b", "c"],
    "edges": [{"cost": 0.5}, {"cost": 0.75}],
    "objective": 1.25,
}


class Recorder:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answers: dict[tuple[str, str], tuple[int, Any, dict[str, str]]] = {
            ("POST", SOLVE_PATH): (200, SOLVE, {}),
            ("GET", DETAIL_PATH): (200, DETAIL, {}),
            ("POST", SAVE_PATH): (200, SAVED, {"ETag": '"saved-version"'}),
            ("POST", SCORE_PATH): (200, SCORE, {}),
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status, body, headers = self.answers[(request.method, request.url.raw_path.decode())]
        return httpx.Response(status, json=body, headers=headers)

    def calls(self) -> list[tuple[str, str]]:
        return [(request.method, request.url.raw_path.decode()) for request in self.requests]


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Recorder]:
    recorder = Recorder()
    monkeypatch.setattr(dj_reorder_cli, "resolve_verified_origin", lambda _lock: ORIGIN)
    monkeypatch.setattr(
        dj_reorder_cli,
        "DjPlayItService",
        functools.partial(dj_reorder_cli.DjPlayItService, transport=httpx.MockTransport(recorder)),
    )
    yield recorder


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, Any]:
    code = dj_cli.run(argv, lock=None)
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("flags", [["--dry-run", "--json"], []], ids=["dry-run", "default"])
def test_reorder_dry_run_prints_the_solve_and_writes_nothing(
    engine: Recorder, capsys: pytest.CaptureFixture[str], flags: list[str]
) -> None:
    """[if] opendj dj reorder P runs as a dry run [then] it prints the solve exactly as returned and sends no write."""
    code, document = _run(["reorder", "P", *flags], capsys)
    assert code == EXIT_CONFIRMED
    assert document == SOLVE
    assert engine.calls() == [("POST", SOLVE_PATH)]
    assert json.loads(engine.requests[0].content) == {}


def test_reorder_apply_saves_the_solve_order_with_the_solve_etag(
    engine: Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] opendj dj reorder P --apply runs [then] it saves the mapped memberships once under the solve's etag and prints the new etag."""
    code, document = _run(["reorder", "P", "--apply", "--json"], capsys)
    assert code == EXIT_CONFIRMED
    assert engine.calls() == [("POST", SOLVE_PATH), ("GET", DETAIL_PATH), ("POST", SAVE_PATH)]
    save = engine.requests[-1]
    assert json.loads(save.content) == {"item_ids": ["m-b", "m-a"]}
    assert save.headers["If-Match"] == SOLVE["etag"]
    assert document == {"applied": True, "etag": '"saved-version"', "saved": SAVED, "solve": SOLVE}


def test_reorder_apply_reports_a_stale_solve_and_does_not_retry(
    engine: Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] --apply runs and save-order answers 412 [then] it exits non-zero, prints the stale-etag refusal and made one write."""
    engine.answers[("POST", SAVE_PATH)] = (412, {"error": "precondition_failed"}, {})
    code, document = _run(["reorder", "P", "--apply", "--json"], capsys)
    assert code == EXIT_FAILED
    assert document["error"] == "stale_solve"
    assert document["status_code"] == 412
    assert engine.calls().count(("POST", SAVE_PATH)) == 1


def test_score_order_posts_the_order_and_prints_the_response(
    engine: Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] opendj dj score-order P --order a,b,c --json runs [then] it posts {order: [a, b, c]} to the score route and prints the response."""
    code, document = _run(["score-order", "P", "--order", "a,b,c", "--json"], capsys)
    assert code == EXIT_CONFIRMED
    assert engine.calls() == [("POST", SCORE_PATH)]
    assert json.loads(engine.requests[0].content) == {"order": ["a", "b", "c"]}
    assert document == SCORE


@pytest.mark.parametrize(
    "argv",
    [
        ["reorder", "P", "--dry-run", "--apply"],
        ["reorder"],
        ["score-order", "P"],
        ["score-order", "P", "--order", ","],
        ["score-order", "P", "--order", ""],
    ],
)
def test_usage_errors_exit_2_and_send_nothing(
    engine: Recorder, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    """[if] a reorder or score-order call is malformed [then] it exits 2 and sends nothing."""
    code, document = _run(argv, capsys)
    assert code == dj_reorder_cli.EXIT_USAGE
    assert document["error"] == "usage"
    assert engine.requests == []
