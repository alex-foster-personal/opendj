"""AGENT-8332/54: a load onto a playing deck says it was blocked and how to override.

Tue 3 Nov 2026: `opendj load 1 <id>` onto a playing deck printed
"verdict: unconfirmed - the page accepted the order but the mirror says
otherwise" although the page had refused the step and said why. An agent
reading the verdict line was never told the deck was playing.

[if] a load onto a playing deck is not verdict `blocked`, exit 6, naming the deck, its track and position and the replace_playing override [then] fail, [else stop].
[if] a load with replace_playing=true does not stop the deck, land the new track and confirm naming the track it stopped [then] fail, [else stop].
[if] a step failing for any other reason reads other than `failed` with the page's error [then] fail, [else stop].
[if] an MCP `command` load refused the same way lacks verdict blocked and the override order [then] fail, [else stop].
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from apps.opendj_cli import EXIT_BLOCKED, EXIT_CONFIRMED, EXIT_FAILED
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.blocked import blocked_steps
from apps.opendj_cli.verbs import parse_invocation
from tests.opendj_cli.conftest import Engine, PerformancePage
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = pytest.mark.requirement("AGENT-8332")


def _argv(engine: Engine, *tokens: str) -> list[str]:
    return ["--lock", str(engine.lock_path), *tokens]


def _playing_deck_1(page: PerformancePage) -> None:
    deck = page.mirror["decks"]["1"]
    deck.update(
        stable_id="old-track",
        title="Old Track",
        playing=True,
        audible=True,
        position={"ms": 83_500.0, "bars_beats": "40.1", "phrase": 5},
    )
    page.wait_for_publish_after(page.publishes_started(), "the playing deck 1 mirror")


def test_load_onto_a_playing_deck_is_blocked_and_names_the_override(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    page = engine.page()
    page.start()
    try:
        _playing_deck_1(page)
        assert main(_argv(engine, "load", "1", "new-track")) == EXIT_BLOCKED
        assert page.mirror["decks"]["1"]["stable_id"] == "old-track"
    finally:
        page.stop()
    verdict = capsys.readouterr().out.splitlines()[-1]
    assert verdict.startswith('verdict: blocked - deck 1 is playing "Old Track" at 1:23')
    assert "opendj load 1 new-track replace_playing=true" in verdict
    assert "check in with the user" in verdict
    assert "accepted the order" not in verdict


def test_blocked_json_carries_the_reason_and_the_override_order(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    page = engine.page()
    page.start()
    try:
        _playing_deck_1(page)
        assert main(_argv(engine, "--json", "load", "1", "new-track")) == EXIT_BLOCKED
    finally:
        page.stop()
    document = json.loads(capsys.readouterr().out)
    assert document["verdict"] == "blocked"
    assert document["unconfirmed"] == []
    [blocked] = document["blocked"]
    assert blocked["reason"] == "deck_playing"
    assert (blocked["deck"], blocked["title"], blocked["position_ms"]) == (1, "Old Track", 83500)
    assert blocked["override_order"] == {
        "single": {"type": "load", "deck": 1, "stable_id": "new-track", "replace_playing": True}
    }


@pytest.mark.requirement("AGENT-8332b")
def test_replace_playing_stops_the_deck_loads_and_says_what_it_stopped(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    page = engine.page()
    page.start()
    try:
        _playing_deck_1(page)
        code = main(_argv(engine, "load", "1", "new-track", "replace_playing=true"))
        assert code == EXIT_CONFIRMED
        assert page.mirror["decks"]["1"]["stable_id"] == "new-track"
        assert page.mirror["decks"]["1"]["playing"] is False
    finally:
        page.stop()
    assert page.orders[-1]["payload"] == {"type": "load", "deck": 1, "stable_id": "new-track", "replace_playing": True}
    out = capsys.readouterr().out
    assert 'replaced playing deck 1: stopped "Old Track" at 1:23' in out
    assert "verdict: confirmed (decks.1.stable_id == 'new-track'" in out


def test_a_failed_step_reads_failed_not_accepted(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    page = engine.page()
    page.fail_every_order = True
    page.start()
    try:
        assert main(_argv(engine, "load", "1", "new-track")) == EXIT_FAILED
    finally:
        page.stop()
    verdict = capsys.readouterr().out.splitlines()[-1]
    assert verdict == "verdict: failed - the page refused the order (the page refused this order)"


@pytest.mark.requirement("AGENT-8332b")
def test_replace_playing_is_a_load_argument_and_defaults_off() -> None:
    assert "replace_playing" not in parse_invocation(["load", "1", "abc"]).command
    assert parse_invocation(["load", "1", "abc", "replace_playing=true"]).command == {
        "type": "load",
        "deck": 1,
        "stable_id": "abc",
        "replace_playing": True,
    }


def test_mcp_command_reports_blocked_with_the_override(engine: Engine) -> None:
    """The real `opendj mcp` server over stdio, against the same engine and page."""
    from tests.opendj_cli import mcp_support

    page = engine.page()
    page.start()
    try:
        _playing_deck_1(page)
        result = mcp_support.call_tool(engine.lock_path, "command", {"verb": "load", "args": ["1", "new-track"]})
    finally:
        page.stop()
    document: dict[str, Any] = mcp_support.tool_payload(result)
    assert document["verdict"] == "blocked"
    assert document["blocked"][0]["override_cli"] == "opendj load 1 new-track replace_playing=true"
    assert document["steps"][0]["code"] == "deck_playing"
    assert page.mirror["decks"]["1"]["stable_id"] == "old-track"


def test_a_refusal_without_deck_detail_is_malformed_not_guessed() -> None:
    from apps.opendj_cli.client import MalformedResult

    with pytest.raises(MalformedResult):
        blocked_steps([{"status": "failed", "code": "deck_playing"}])
