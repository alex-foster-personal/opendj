"""OJ beat FX and colour FX tools against the real loopback engine (#14193).

[if] fx_beat is called with target 2, effect echo, beats 4 [then] the posted order equals what the CLI parser builds for beat_fx, [else stop].
[if] effect flanger is passed [then] the tool fails invalid_arguments naming the allowed effects, [else stop].
[if] the tools are listed [then] both gates are confirm, [else stop].
"""

from __future__ import annotations

import asyncio

import pytest

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure
from apps.engine_core.assistant.oj_tools.fx import TOOLS
from apps.opendj_cli.catalog import BEAT_FX_EFFECT_VALUES, COLOR_FX_EFFECT_VALUES
from apps.opendj_cli.orders import single
from apps.opendj_cli.verbs import parse_invocation
from tests.engine_core.test_assistant_agent import Page, _engine_app, serving


def _run(tool_name: str, base_url: str, args: dict[str, object]) -> object:
    spec = {tool.name: tool for tool in TOOLS}[tool_name]

    async def call() -> object:
        return await spec.run(ToolContext(base_url=base_url, audible=False), args)

    return asyncio.run(call())


def test_fx_beat_posts_the_cli_parser_order(tmp_path) -> None:
    """[if] fx_beat is called with target 2, effect echo, beats 4 [then] the posted order equals what the CLI parser builds for beat_fx, [else stop]."""
    with serving(_engine_app(tmp_path), "the fx OJ engine") as engine, Page(engine).open() as page:
        result = _run("fx_beat", engine, {"target": "2", "effect": "echo", "beats": 4})

    assert result["order"] == single(parse_invocation(["beat_fx", "2", "echo", "4"]))
    assert [order["payload"] for order in page.orders] == [result["order"]["single"]]


@pytest.mark.parametrize(
    ("tool", "args", "allowed"),
    [
        ("fx_beat", {"target": "2", "effect": "flanger"}, BEAT_FX_EFFECT_VALUES),
        ("fx_color", {"deck": "2", "effect": "flanger"}, COLOR_FX_EFFECT_VALUES),
    ],
)
def test_unknown_effect_fails_naming_the_allowed_effects(tmp_path, tool: str, args: dict, allowed: tuple) -> None:
    """[if] effect flanger is passed [then] the tool fails invalid_arguments naming the allowed effects, [else stop]."""
    with serving(_engine_app(tmp_path), "the fx OJ engine") as engine, pytest.raises(ToolFailure) as caught:
        _run(tool, engine, args)

    assert caught.value.code == "invalid_arguments"
    assert "flanger" in str(caught.value)
    assert all(effect in str(caught.value) for effect in allowed)


def test_both_fx_tools_require_confirmation() -> None:
    """[if] the tools are listed [then] both gates are confirm, [else stop]."""
    assert {tool.name: tool.gate for tool in TOOLS} == {"fx_beat": "confirm", "fx_color": "confirm"}
