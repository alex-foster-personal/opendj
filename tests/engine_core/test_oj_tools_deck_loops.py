"""OJ deck loop, beat jump and hot cue tools against the real loopback engine (#14191).

[if] deck_beat_loop is called with deck 1 and 8 beats [then] the posted order equals what the CLI parser builds for beat_loop, [else stop].
[if] deck_hot_cue_trigger gets slot Z [then] it fails invalid_arguments before any request, [else stop].
[if] the tools are listed [then] every gate is confirm, [else stop].
"""

from __future__ import annotations

import asyncio

import pytest

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure
from apps.engine_core.assistant.oj_tools.deck_loops import TOOLS
from apps.opendj_cli.orders import single
from apps.opendj_cli.verbs import parse_invocation
from tests.engine_core.test_assistant_agent import Page, _engine_app, serving


def _run(tool_name: str, base_url: str, args: dict[str, object]) -> object:
    spec = {tool.name: tool for tool in TOOLS}[tool_name]

    async def call() -> object:
        return await spec.run(ToolContext(base_url=base_url, audible=False), args)

    return asyncio.run(call())


def test_beat_loop_posts_the_cli_parser_order(tmp_path) -> None:
    """[if] deck_beat_loop is called with deck 1 and 8 beats [then] the posted order equals what the CLI parser builds for beat_loop, [else stop]."""
    with serving(_engine_app(tmp_path), "the deck loops OJ engine") as engine, Page(engine).open() as page:
        result = _run("deck_beat_loop", engine, {"deck": 1, "beats": 8})

    assert result["order"] == single(parse_invocation(["beat_loop", "1", "8"]))
    assert [order["payload"] for order in page.orders] == [result["order"]["single"]]


def test_hot_cue_slot_z_fails_before_any_request(tmp_path) -> None:
    """[if] deck_hot_cue_trigger gets slot Z [then] it fails invalid_arguments before any request, [else stop]."""
    # No page is open: a request would fail no_performance_page, so invalid_arguments proves none was sent.
    with serving(_engine_app(tmp_path), "the deck loops OJ engine") as engine, pytest.raises(ToolFailure) as caught:
        _run("deck_hot_cue_trigger", engine, {"deck": 1, "slot": "Z"})

    assert caught.value.code == "invalid_arguments"
    assert "Z" in str(caught.value)


def test_all_deck_loop_tools_require_confirmation() -> None:
    """[if] the tools are listed [then] every gate is confirm, [else stop]."""
    assert {tool.name: tool.gate for tool in TOOLS} == {
        "deck_beat_loop": "confirm",
        "deck_loop_exit": "confirm",
        "deck_beat_jump": "confirm",
        "deck_hot_cue_trigger": "confirm",
    }
