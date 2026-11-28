"""OJ mixer tools against the real loopback engine.

[if] OJ approves ``mixer_eq`` deck 2 band low value 0 [then] the page receives
exactly the order ``opendj eq 2 low 0`` builds, [else stop].
[if] OJ passes a band outside low/mid/high [then] it reports invalid_arguments
before any request, [else stop].
[if] the mixer tools are listed [then] every gate is confirm and each
description names its opendj verb, [else stop].
"""

from __future__ import annotations

import asyncio

import pytest

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure
from apps.engine_core.assistant.oj_tools.mixer import TOOLS
from apps.opendj_cli.orders import single
from apps.opendj_cli.verbs import parse_invocation
from tests.engine_core.test_assistant_agent import Page, _engine_app, serving


def _run(tool_name: str, base_url: str, args: dict[str, object]) -> object:
    spec = {tool.name: tool for tool in TOOLS}[tool_name]

    async def call() -> object:
        return await spec.run(ToolContext(base_url=base_url, audible=False), args)

    return asyncio.run(call())


def test_mixer_eq_posts_the_order_opendj_eq_builds(tmp_path) -> None:
    with serving(_engine_app(tmp_path), "the mixer OJ engine") as engine, Page(engine).open() as page:
        result = _run("mixer_eq", engine, {"deck": 2, "band": "low", "value": 0})

    assert result["order"] == single(parse_invocation(["eq", "2", "low", "0"]))
    assert [order["payload"] for order in page.orders] == [result["order"]["single"]]


def test_a_band_outside_low_mid_high_fails_before_any_request() -> None:
    # An unroutable base URL: any request would fail engine_unreachable, not invalid_arguments.
    with pytest.raises(ToolFailure) as caught:
        _run("mixer_eq", "http://127.0.0.1:9", {"deck": 2, "band": "bass", "value": 0})

    assert caught.value.code == "invalid_arguments"


def test_every_mixer_tool_is_confirm_gated_and_names_its_verb() -> None:
    verbs = {
        "mixer_fader": "fader",
        "mixer_eq": "eq",
        "mixer_filter": "filter",
        "mixer_trim": "trim",
        "mixer_crossfader": "crossfader",
        "mixer_channel_cue": "channel_cue",
        "mixer_master_volume": "master_volume",
    }
    assert {tool.name for tool in TOOLS} == set(verbs)
    for tool in TOOLS:
        assert tool.gate == "confirm", tool.name
        assert f"opendj {verbs[tool.name]} " in tool.description, tool.name
