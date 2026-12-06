"""AGENT-17258: a stem control on a deck that cannot take it is refused with a stable code, on every surface.

The 1.0.0-alpha.3 build-3 walk sent ``opendj stem_mute 1 vocal true`` to a deck
with no stems: the CLI said "accepted" and nothing happened. The page now
refuses such an order where agent orders enter it (``agent-stem-refusal.ts``),
and the failed step carries ``code`` beside its text. These tests drive the
real CLI ``main``, the real ``opendj mcp`` server over stdio and plain
``POST /api/v1/commands`` against a real engine whose page fixture models that
refusal (``_stem_refusal`` below, pinned to the page source).

[if] a stem control on a deck with no stems exits 0 or its step has no code [then] fail, [else stop].
[if] the CLI, MCP ``command`` and ``POST /api/v1/commands`` do not all carry ``no_stems`` and the next step [then] fail, [else stop].
[if] the page rewords the refusal and the fixture does not follow [then] fail, [else stop].
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED
from apps.opendj_cli.__main__ import main
from tests.opendj_cli import conftest as page_model
from tests.opendj_cli import mcp_support
from tests.opendj_cli.conftest import Engine, PerformancePage, StepRefused
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = pytest.mark.requirement("AGENT-17258")


def _refuse(code: str, error: str) -> None:
    raise StepRefused({"status": "failed", "error": error, "code": code})


def _stem_refusal(mirror: dict[str, Any], command: dict[str, Any]) -> dict[str, Any]:
    """``agentStemCommandRefusal`` (``agent-stem-refusal.ts``) as the page fixture's model of it.

    Kept here, not in conftest.py, and installed per test by ``_refusing_page``; the wording is
    pinned to the page source by ``test_the_fixture_words_the_refusal_as_the_page_does``.
    """
    deck_id, verb = command["deck"], command["type"]
    deck = mirror["decks"][str(deck_id)]
    stems = deck["stems"]
    if deck["stable_id"] is None:
        _refuse(
            "no_track",
            f"deck {deck_id} is empty; load a track first (opendj load {deck_id} <stable_id>), "
            f"then stem_separate {deck_id} for its stems",
        )
    if stems["status"] == "unavailable":
        _refuse(
            "no_stems",
            f"deck {deck_id} has no stems yet; run stem_separate {deck_id} first "
            f"(or stem_load {deck_id} once a separation has finished), then {verb}",
        )
    if stems["status"] == "loading":
        _refuse(
            "stems_loading",
            f"deck {deck_id} stems are still loading; send {verb} again once decks.{deck_id}.stems.status is ready",
        )
    if stems["status"] == "error":
        _refuse(
            "stems_failed",
            f"deck {deck_id} stems failed to load ({stems.get('error') or 'no reason given'}); "
            f"run stem_load {deck_id} to retry or stem_separate {deck_id} to make them again",
        )
    if command["stem"] not in stems["available_controls"]:
        _refuse(
            "unsupported",
            f"deck {deck_id} stems ({stems.get('layout')}) have no {command['stem']} part; "
            f"available: {', '.join(stems['available_controls'])}",
        )
    return deck


def _set_field(field: str, key: str) -> Any:
    def apply(mirror: dict[str, Any], command: dict[str, Any]) -> None:
        _stem_refusal(mirror, command)["stems"]["controls"][command["stem"]][field] = command[key]

    return apply


@pytest.fixture(autouse=True)
def _refusing_page(monkeypatch: pytest.MonkeyPatch) -> None:
    for verb, field, key in (
        ("stem_mute", "muted", "muted"),
        ("stem_solo", "solo", "solo"),
        ("stem_gain", "gain", "value"),
        ("stem_fx_send", "fx_send", "value"),
    ):
        monkeypatch.setitem(page_model._EXECUTORS, verb, _set_field(field, key))


_SOURCE = Path(__file__).resolve().parents[2] / "apps/webui/frontend/src/lib/rb/agent-stem-refusal.ts"
_NO_STEMS = (
    "deck 1 has no stems yet; run stem_separate 1 first (or stem_load 1 once a separation has finished), then stem_mute"
)


def _argv(engine: Engine, *tokens: str) -> list[str]:
    return ["--lock", str(engine.lock_path), *tokens]


def _hold(page: PerformancePage, stable_id: str | None, stems: dict[str, Any]) -> None:
    deck = page.mirror["decks"]["1"]
    deck["stable_id"] = stable_id
    deck["stems"].update(stems)


def _run(engine: Engine, stable_id: str | None, stems: dict[str, Any], *tokens: str) -> tuple[int, PerformancePage]:
    page = engine.page()
    _hold(page, stable_id, stems)
    page.start()
    try:
        return main(_argv(engine, *tokens)), page
    finally:
        page.stop()


def test_stem_mute_on_a_deck_with_no_stems_is_refused_with_its_code(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    code, page = _run(engine, "track-a", {"status": "unavailable"}, "stem_mute", "1", "vocal", "true")
    assert code == EXIT_FAILED
    assert (
        capsys.readouterr().out.splitlines()[-1]
        == f"verdict: failed - the page refused the order (no_stems: {_NO_STEMS})"
    )
    assert page.mirror["decks"]["1"]["stems"]["controls"]["vocal"]["muted"] is False


def test_the_json_step_carries_the_code(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    code, _page = _run(engine, "track-a", {"status": "unavailable"}, "--json", "stem_solo", "1", "drums", "true")
    assert code == EXIT_FAILED
    step = json.loads(capsys.readouterr().out)["groups"][0]["steps"][0]
    assert step["status"] == "failed"
    assert step["code"] == "no_stems"
    assert "run stem_separate 1 first" in step["error"]


@pytest.mark.parametrize(
    ("stable_id", "stems", "expected"),
    [
        (None, {"status": "unavailable"}, "no_track: deck 1 is empty; load a track first"),
        ("track-a", {"status": "loading"}, "stems_loading: deck 1 stems are still loading"),
        (
            "track-a",
            {"status": "error", "error": "decode failed"},
            "stems_failed: deck 1 stems failed to load (decode failed)",
        ),
        (
            "track-a",
            {"status": "ready", "layout": "roformer2", "available_controls": ["vocal", "instrumental"]},
            "unsupported: deck 1 stems (roformer2) have no drums part",
        ),
    ],
)
def test_each_reason_has_its_own_code(
    engine: Engine, capsys: pytest.CaptureFixture[str], stable_id: str | None, stems: dict[str, Any], expected: str
) -> None:
    code, _page = _run(engine, stable_id, stems, "stem_gain", "1", "drums", "0.2")
    assert code == EXIT_FAILED
    assert expected in capsys.readouterr().out


def test_a_deck_with_ready_stems_takes_the_control(engine: Engine) -> None:
    stems = {"status": "ready", "available_controls": ["vocal", "instrumental", "drums"]}
    code, page = _run(engine, "track-a", stems, "stem_mute", "1", "vocal", "true")
    assert code == EXIT_CONFIRMED
    assert page.mirror["decks"]["1"]["stems"]["controls"]["vocal"]["muted"] is True


def test_http_and_mcp_carry_the_same_code(engine: Engine) -> None:
    page = engine.page()
    _hold(page, "track-a", {"status": "unavailable"})
    page.start()
    try:
        response = httpx.post(
            f"http://127.0.0.1:{engine.port}/api/v1/commands",
            json={"single": {"type": "stem_mute", "deck": 1, "stem": "vocal", "muted": True}},
            timeout=30,
        )

        async def _mcp() -> dict[str, Any]:
            async with mcp_support.session(mcp_support.stdio_params(engine.lock_path)) as session:
                document = await session.call_tool("command", {"verb": "stem_mute", "args": ["1", "vocal", "true"]})
            return mcp_support.tool_payload(document)

        mcp_document = asyncio.run(_mcp())
    finally:
        page.stop()
    http_step = response.json()["steps"][0]
    mcp_step = mcp_document["steps"][0]
    for step in (http_step, mcp_step):
        assert step["status"] == "failed"
        assert step["code"] == "no_stems"
        assert step["error"] == _NO_STEMS


@pytest.mark.parametrize(
    "fragment",
    [
        "`deck ${deckId} is empty; load a track first (opendj load ${deckId} <stable_id>), then stem_separate ${deckId} for its stems`",
        "`deck ${deckId} has no stems yet; run stem_separate ${deckId} first (or stem_load ${deckId} once a separation has finished), then ${verb}`",
        "`deck ${deckId} stems are still loading; send ${verb} again once decks.${deckId}.stems.status is ready`",
        "`deck ${deckId} stems failed to load (${stems.error ?? 'no reason given'}); run stem_load ${deckId} to retry or stem_separate ${deckId} to make them again`",
        "`deck ${deckId} stems (${String(stems.layout)}) have no ${order.stem} part; available: ${stems.available_controls.join(', ')}`",
    ],
)
def test_the_fixture_words_the_refusal_as_the_page_does(fragment: str) -> None:
    assert fragment in _SOURCE.read_text(encoding="utf-8")
