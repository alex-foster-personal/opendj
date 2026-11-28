"""``opendj set tracklist``: a recorded set's tracklist, as the route serves it (#10390, agent parity).

[if] set tracklist asks the wrong route, alters the body, requests an unknown format, or hides a 404 [then] agents cannot read it, [else stop].
"""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from apps.opendj_cli import EXIT_CONFIRMED, set_cli

pytestmark = pytest.mark.requirement("AGENT-15913")

MD = b"# Friday set\n\n1. [00:00] Art\xc3\xa9 - Title\n"


def _mock(monkeypatch: pytest.MonkeyPatch, answer: Callable[[httpx.Request], httpx.Response]) -> list[str]:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.raw_path.decode()}")
        return answer(request)

    monkeypatch.setattr(
        set_cli,
        "_http_request",
        lambda *, lock: (httpx.Client(transport=httpx.MockTransport(handler)), "http://engine.test"),
    )
    return seen


def test_md_requests_the_md_route_and_prints_its_body_byte_for_byte(
    monkeypatch: pytest.MonkeyPatch, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    """[if] set tracklist S --format md runs [then] it GETs /api/sets/S/tracklist.md and prints the body byte for byte, [else stop]."""
    seen = _mock(monkeypatch, lambda _r: httpx.Response(200, content=MD, headers={"content-type": "text/markdown"}))
    assert set_cli.run(["tracklist", "S", "--format", "md"]) == EXIT_CONFIRMED
    assert seen == ["GET /api/sets/S/tracklist.md"]
    assert capsysbinary.readouterr().out == MD


def test_json_asks_the_json_route_and_an_unknown_format_sends_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] --format json is given [then] it GETs /tracklist, and an unknown format is a usage error naming the formats, unsent, [else stop]."""
    seen = _mock(monkeypatch, lambda _r: httpx.Response(200, json={"rows": []}))
    assert set_cli.run(["tracklist", "S", "--format=json"]) == EXIT_CONFIRMED
    assert seen == ["GET /api/sets/S/tracklist"]

    seen.clear()
    capsys.readouterr()
    assert set_cli.run(["tracklist", "S", "--format", "xml"]) != EXIT_CONFIRMED
    err = capsys.readouterr().err
    assert seen == []
    for fmt in set_cli.TRACKLIST_FORMATS:
        assert fmt in err


def test_a_404_exits_non_zero_with_the_routes_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the route answers 404 [then] the command exits non-zero and prints the route's message, [else stop]."""
    _mock(monkeypatch, lambda _r: httpx.Response(404, json={"detail": "session not found"}))
    assert set_cli.run(["tracklist", "missing"]) != EXIT_CONFIRMED
    assert "session not found" in capsys.readouterr().err
