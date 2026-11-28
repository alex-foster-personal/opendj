"""B2BNEAR-05: the Nearby MCP tools and ``opendj b2b_nearby`` map onto the panel's real routes.

[if] a b2b_nearby_* tool or CLI action names a method + path the engine does not serve [then] fail
[if] calling any b2b_nearby_* tool against the real engine hits a missing route (404 Not Found / 405) [then] fail
[if] a tool reaches its route but not its handler (no named outcome) [then] fail
[if] each b2b_nearby tool or CLI action runs against the real engine [then] it reaches its route's handler, [else stop]
"""

from __future__ import annotations

import asyncio
import json
import secrets
from typing import Any

import pytest
from fastapi.routing import APIRoute

from apps.opendj_cli import b2b_nearby_cli
from apps.opendj_cli.b2b_nearby_cli import NEARBY_ROUTES
from apps.opendj_cli.mcp_b2b_nearby_tools import B2B_NEARBY_TOOLS
from tests.opendj_cli import mcp_support
from tests.opendj_cli.b2b_support import assert_bonjour_unavailable_here
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = pytest.mark.requirement("B2BNEAR-05")

CALLS: dict[str, dict[str, Any]] = {
    "b2b_nearby_list": {},
    "b2b_nearby_set_accepting": {"accepting": True},
    "b2b_nearby_ask": {"id": "f" * 32},
    "b2b_nearby_cancel_ask": {},
    "b2b_nearby_requests": {},
    "b2b_nearby_accept": {"request_id": "nope"},
    "b2b_nearby_decline": {"request_id": "nope"},
    "b2b_nearby_reconnect": {"id": "f" * 32},
}


#: The tools that start (or need) this laptop's Bonjour listing; on a host without Bonjour each
#: is refused mdns_unavailable (B2BPAIR-09) before any other check.
LISTING_TOOLS = ("b2b_nearby_list", "b2b_nearby_set_accepting", "b2b_nearby_ask", "b2b_nearby_reconnect")
#: The local-state tools and the refusal their real handler names with nothing pending.
LOCAL_REFUSALS = {
    "b2b_nearby_cancel_ask": "no_request",
    "b2b_nearby_accept": "no_request",
    "b2b_nearby_decline": "no_request",
}


class _FlagOn:
    def enabled(self, flag_id: str) -> bool:
        return flag_id == "link.tempo_sync"


def _error(result: Any) -> dict[str, Any]:
    text = result.content[0].text
    return json.loads(text[text.index("{") :])  # type: ignore[no-any-return]


def test_every_nearby_action_names_a_served_route(engine: Engine) -> None:
    served = {(m, r.path) for r in engine.app.routes if isinstance(r, APIRoute) for m in r.methods}
    for action, (method, path, _arg, _timeout) in NEARBY_ROUTES.items():
        route = path.split("?")[0].replace("{arg}", "{request_id}")
        assert (method, route) in served, f"if {action} -> {method} {route} is not served then the CLI/MCP twin is dead"
    assert set(B2B_NEARBY_TOOLS.values()) == set(NEARBY_ROUTES) and set(CALLS) == set(B2B_NEARBY_TOOLS)


def test_cli_usage_is_refused_before_any_network() -> None:
    assert b2b_nearby_cli.run(["accepting", "maybe"], as_json=True) != 0
    assert b2b_nearby_cli.run(["ask"], as_json=True) != 0
    assert b2b_nearby_cli.run(["nope"], as_json=True) != 0


async def _call_all(engine: Engine) -> dict[str, Any]:
    async with mcp_support.session(mcp_support.stdio_params(engine.lock_path)) as session:
        listed = {tool.name for tool in (await session.list_tools()).tools}
        assert set(CALLS) <= listed, f"tools not registered: {set(CALLS) - listed}"
        return {tool: await session.call_tool(tool, arguments) for tool, arguments in CALLS.items()}


def test_every_nearby_tool_reaches_its_real_handler(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)
    monkeypatch.setenv("MDT_B2B_MDNS_TYPE", f"_odjt{secrets.token_hex(3)}._tcp")
    results = asyncio.run(_call_all(engine))
    try:
        # These never start the listing, so they reach their own handlers with or without Bonjour.
        assert results["b2b_nearby_requests"].structured_content == {"accepting": True, "requests": []}
        expected = dict(LOCAL_REFUSALS)
        if results["b2b_nearby_list"].is_error:  # no Bonjour here: each listing tool names why
            for tool in LISTING_TOOLS:
                assert results[tool].is_error, (
                    f"{tool} answered with no listing behind it: {results[tool].content[0].text}"
                )
                detail = _error(results[tool])["detail"]
                assert_bonjour_unavailable_here(detail["code"], detail["message"])
        else:
            listing = results["b2b_nearby_list"].structured_content
            assert listing["me"]["listed"] is True and listing["me"]["accepting"] is True
            assert results["b2b_nearby_set_accepting"].structured_content["me"]["accepting"] is True
            expected |= {"b2b_nearby_ask": "not_nearby", "b2b_nearby_reconnect": "not_paired"}
        for tool, code in expected.items():
            assert results[tool].is_error and _error(results[tool])["error"] == code, results[tool].content[0].text
    finally:
        engine.app.state.b2b_nearby_service.stop()
        engine.app.state.b2b_pairing_service.shutdown()
