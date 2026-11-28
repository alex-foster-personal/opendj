"""SAMPLER agent parity (EDGESAMP-13, #10786): an agent drives the edge sampler through MCP tools.

The real ``opendj mcp`` server over stdio sends each order to a real engine, whose open
performance page claims it. Nothing is injected into the sampler store: every step is an MCP
``command`` call, and the test reads back only what reached the page.

[if] ``command`` with verb ``sampler_trigger`` does not reach the page as that bus command [then] fail, [else stop].
[if] the matching ``sampler_stop`` and the ``sampler_stop_all`` teardown do not follow it in order [then] fail, [else stop].
[if] a sampler verb with a bad ref reaches the page at all [then] fail, [else stop].

The page fixture records orders without modelling sampler voices, so the voice state itself
(``sampler.voices`` on the mirror) is checked by the frontend unit tests, not here.
"""

from __future__ import annotations

import asyncio
from typing import Any

from tests.opendj_cli import mcp_support
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

_STEPS: list[tuple[str, list[str], dict[str, Any]]] = [
    ("sampler_trigger", ["S1-01"], {"type": "sampler_trigger", "ref": "S1-01"}),
    ("sampler_stop", ["S1-01"], {"type": "sampler_stop", "ref": "S1-01"}),
    ("sampler_stop_all", [], {"type": "sampler_stop", "all": True}),
]


async def _drive(engine: Engine) -> tuple[list[dict[str, Any]], str]:
    """Run every step and one bad ref over one MCP session; answer the payloads and the refusal."""
    async with mcp_support.session(mcp_support.stdio_params(engine.lock_path)) as session:
        documents = [await session.call_tool("command", {"verb": verb, "args": args}) for verb, args, _ in _STEPS]
        refused = await session.call_tool("command", {"verb": "sampler_trigger", "args": ["S1-5"]})
    assert refused.is_error, "a bad ref was accepted"
    return [mcp_support.tool_payload(document) for document in documents], mcp_support.tool_text(refused)


def test_an_agent_triggers_and_stops_a_slot_through_mcp_and_tears_down(engine: Engine) -> None:
    """[if] MCP trigger, stop and stop-all do not reach the page in order, or a bad ref does [then] fail, [else stop]."""
    page = engine.page()
    page.apply_commands = False  # the page fixture has no sampler model; it records and succeeds
    page.start()
    try:
        payloads, refusal = asyncio.run(_drive(engine))
    finally:
        page.stop()
    assert [order["payload"] for order in page.orders] == [expected for _, _, expected in _STEPS]
    assert [payload["steps"][0]["status"] for payload in payloads] == ["succeeded"] * len(_STEPS)
    assert "S1-05 or R-03" in refusal
