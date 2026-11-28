"""B2BPAIR-04: the B2B Link MCP tools map onto the panel's real routes and verbs.

[if] a b2b_* HTTP tool names a method + path the engine does not serve [then] fail
[if] a b2b_* verb tool names a verb the catalog does not declare [then] fail
[if] calling any b2b_* tool against the real engine hits a missing route (404 Not Found / 405) [then] fail
[if] a verb tool does not reach the performance page as its bus order [then] fail
[if] link-drop-policy.ts lands and no play solo / rejoin tool exists [then] fail
[if] each b2b_* tool runs against the real engine [then] it reaches a served route or a declared verb, [else stop]
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import APIRoute

from apps.opendj_cli.catalog import VERB_NAMES
from apps.opendj_cli.mcp_b2b_tools import B2B_HTTP_TOOLS, B2B_VERB_FOLLOW_UPS, B2B_VERB_TOOLS
from tests.opendj_cli import mcp_support
from tests.opendj_cli.b2b_support import assert_bonjour_unavailable_here
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = pytest.mark.requirement("B2BPAIR-04")

REPO = Path(__file__).resolve().parents[2]
DROP_POLICY = REPO / "apps/webui/frontend/src/lib/rb/link/link-drop-policy.ts"

#: Arguments for each tool's live call; every tool in both tables must have a row.
CALLS: dict[str, dict[str, Any]] = {
    "b2b_link_status": {},
    "b2b_continuity": {"since_seq": 0, "limit": 10},
    "b2b_pairing_status": {},
    "b2b_multicast": {},
    "link_relay": {},
    "b2b_room": {},
    "b2b_speakers_set": {"speakers_on": False},
    "b2b_partner_audio_status": {},
    "b2b_partner_audio_send": {"on": False},
    "b2b_partner_audio_receive": {"on": True},
    "b2b_partner_audio_gain": {"gain": 0.5},
    # B2BBOOTH-18: no partner here, so open is refused no_peer and every intent not_open (named outcomes).
    "b2b_booth_state": {},
    "b2b_booth_start": {"audio_laptop": "this"},
    "b2b_booth_open": {"side": "inviter"},
    "b2b_booth_op": {"op": {"op": "loop_off", "deck": 3}},
    "b2b_booth_grab": {"unit": "xfader"},
    "b2b_booth_release": {"unit": "deck:1"},
    "b2b_booth_answer": {"unit": "deck:1", "answer": "yield"},
    "b2b_booth_control": {"unit": "strip:1", "ctl": "trim", "value": 0.5},
    "b2b_booth_settings": {"audio_laptop": "joiner"},
    "b2b_booth_log": {"since": 0},
    "b2b_booth_quality": {},
    "b2b_booth_quality_clear": {},
    "b2b_booth_close": {},
    "b2b_link_tempo": {"bpm": 128.0},
    "b2b_invite_create": {},
    "b2b_invite_cancel": {},
    "b2b_invite_accept": {"code": "abc"},
    "b2b_pairing_forget": {},
    "b2b_internet_status": {},
    "b2b_internet_invite": {},
    "b2b_internet_cancel": {},
    "b2b_internet_accept": {"code": "12-K7Q-4MX"},
    "b2b_internet_forget": {},
    "b2b_peer_now_playing": {},
    "b2b_shouts": {},
    "b2b_shout_send": {"preset_id": "nope"},
    "b2b_shout_reply": {"shout_id": "nope", "reply": "up"},
    "b2b_cursor_peer": {},
    "b2b_cursor_send": {"anchor": "mixer", "fx": 0.5, "fy": 0.5, "vx": 0.5, "vy": 0.5},
    "b2b_demo_status": {},
    "b2b_demo_start": {"speed": 1.0},
    "b2b_demo_stop": {},
    "b2b_link_join": {},
    "b2b_link_leave": {},
    "b2b_take_over": {},
    "b2b_follow": {},
    "b2b_play_solo": {},
    "b2b_rejoin": {},
}


def _error(result: Any) -> dict[str, Any]:
    text = result.content[0].text
    return json.loads(text[text.index("{") :])  # type: ignore[no-any-return]


class _FlagOn:
    def enabled(self, flag_id: str) -> bool:
        return flag_id in ("link.tempo_sync", "b2b.partner_audio", "b2b.shared_booth")


def _served(engine: Engine) -> set[tuple[str, str]]:
    return {
        (method, route.path) for route in engine.app.routes if isinstance(route, APIRoute) for method in route.methods
    }


def test_every_http_tool_names_a_served_route_and_every_verb_tool_a_declared_verb(engine: Engine) -> None:
    served = _served(engine)
    for tool, (method, path) in B2B_HTTP_TOOLS.items():
        assert (method, path) in served, f"if {tool} -> {method} {path} is not served then the tool is a dead end"
    for tool, (verb, _args) in B2B_VERB_TOOLS.items():
        assert verb in VERB_NAMES, f"if {tool} -> verb {verb} is undeclared then the tool cannot dispatch"
    assert set(CALLS) == set(B2B_HTTP_TOOLS) | set(B2B_VERB_TOOLS)


async def _call_all(engine: Engine) -> dict[str, Any]:
    results: dict[str, Any] = {}
    async with mcp_support.session(mcp_support.stdio_params(engine.lock_path)) as session:
        listed = {tool.name for tool in (await session.list_tools()).tools}
        assert set(CALLS) <= listed, f"tools not registered: {set(CALLS) - listed}"
        for tool, arguments in CALLS.items():
            results[tool] = await session.call_tool(tool, arguments)
    return results


def test_every_b2b_tool_reaches_its_real_endpoint(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)
    # B2BROOM-01: the Speakers store lives next to state.db; keep it out of the repo's data dir.
    monkeypatch.setattr(engine.app.state, "state_db_path", str(tmp_path / "state" / "state.db"))
    monkeypatch.setenv("MDT_B2B_MDNS_TYPE", f"_odjt{secrets.token_hex(3)}._tcp")
    monkeypatch.delenv("MDT_B2B_RELAY_URL", raising=False)
    page = engine.page()
    # The simulated page has no Link executor; it claims and acknowledges, which is the
    # bus hop under test (the browser's setLinkSession / setLinkRole are the TS half).
    page.apply_commands = False
    page.start()
    results = asyncio.run(_call_all(engine))
    for tool, result in results.items():
        if result.is_error:
            error, text = _error(result), result.content[0].text
            assert error.get("detail") != "Not Found" and error.get("status_code") != 405, (
                f"{tool} hit no route: {text}"
            )
            assert error["error"] != "upstream_error" or error.get("status_code") not in (404, 405), f"{tool}: {text}"
    # Named outcomes prove each call went through the real handler, not just any route.
    assert not results["b2b_pairing_status"].is_error
    # B2BMCAST-05: not joined and no partner here, so the verdicts name why (never "ok").
    multicast = results["b2b_multicast"].structured_content
    assert (multicast["link"]["state"], multicast["peer_channel"]["state"]) == ("link_off_local", "none"), multicast
    # LINK-11 parity: not joined here, so the tempo route answers its named 409.
    assert _error(results["b2b_link_tempo"])["status_code"] == 409, results["b2b_link_tempo"].content[0].text
    # B2BRELAY-04: not paired and not joined here, so the relay is idle and says why.
    relay = results["link_relay"].structured_content
    assert (relay["engaged"], relay["mode"], relay["sync"]) == (False, "idle", "none"), relay
    assert _error(results["b2b_invite_accept"])["error"] == "bad_code_format"
    # B2BNET-11/12 parity: no relay URL in this engine, so status names it and the actions refuse by name.
    internet = results["b2b_internet_status"].structured_content
    assert internet["state"] == "unconfigured" and "MDT_B2B_RELAY_URL" in internet["state_reason"], internet
    for tool in ("b2b_internet_invite", "b2b_internet_accept"):
        assert _error(results[tool])["error"] == "relay_unconfigured", results[tool].content[0].text
    # B2BROOM-01..03: the room verdict reaches the real route (no peer configured: absent), and
    # the Speakers switch is stored by the real handler.
    room = results["b2b_room"].structured_content
    assert (room["local"]["speakers_on"], room["local"]["source"], room["peer"]["speakers_on"]) == (
        True,
        "unset",
        "absent",
    ), room
    speakers = results["b2b_speakers_set"].structured_content
    assert (speakers["speakers_on"], speakers["source"]) == (False, "stored"), speakers
    assert _error(results["b2b_peer_now_playing"])["error"] == "no_peer_url"
    # B2BAUDIO-06: the partner-audio tools reach the real route and each writes its own field.
    status = results["b2b_partner_audio_status"].structured_content
    assert (status["peer_configured"], status["applied"]) == (False, None), status
    assert results["b2b_partner_audio_send"].structured_content["intent"]["send"] is False
    assert results["b2b_partner_audio_receive"].structured_content["intent"]["receive"] is True
    assert results["b2b_partner_audio_gain"].structured_content["intent"]["gain"] == 0.5
    # B2BBOOTH-18: the booth tools reach the real routes: off; no partner to reach, so open is refused
    # no_peer and every intent, the settings and close are refused not_open by the engine itself.
    assert results["b2b_booth_state"].structured_content["state"] == "off"
    assert _error(results["b2b_booth_open"])["error"] == "no_peer", results["b2b_booth_open"].content[0].text
    # B2BBOOTH-121: no pairing on this engine, so the front door says so by name.
    assert _error(results["b2b_booth_start"])["error"] == "not_paired", results["b2b_booth_start"].content[0].text
    for tool in (
        "b2b_booth_op",
        "b2b_booth_grab",
        "b2b_booth_release",
        "b2b_booth_answer",
        "b2b_booth_control",
        "b2b_booth_settings",
        "b2b_booth_close",
    ):
        assert _error(results[tool])["error"] == "not_open", f"{tool}: {results[tool].content[0].text}"
    assert results["b2b_booth_log"].structured_content["ops"] == []
    # B2BBOOTH-98: the quality ring is empty here (no page posted), and clearing it answers its ring.
    assert results["b2b_booth_quality"].structured_content["taps"] == []
    assert results["b2b_booth_quality_clear"].structured_content["ring"]["posts"] == 0
    # B2BCURSOR-01 parity: no partner here, so the peer cursor names why; a send lands in this engine's slot.
    peer_cursor = results["b2b_cursor_peer"].structured_content
    assert (peer_cursor["peer"]["reachable"], peer_cursor["peer"]["code"]) == (False, "no_peer_url"), peer_cursor
    assert results["b2b_cursor_send"].structured_content["seq"] == 1, results["b2b_cursor_send"].content[0].text
    # B2BDEMO-04: the demo tools reach the real route (status, start, stop restores nothing-before).
    assert results["b2b_demo_status"].structured_content["active"] is False
    started = results["b2b_demo_start"]
    if started.is_error:  # an empty fixture library: the route names why
        assert _error(started)["error"] == "no_tracks"
    else:
        assert started.structured_content["machine"] == "Demo DJ (DEMO)"
    assert results["b2b_demo_stop"].structured_content["active"] is False
    created = results["b2b_invite_create"]
    if not created.is_error:  # dns-sd present (macOS): a real code came back
        assert len(created.structured_content["code"]) == 7
    else:
        assert_bonjour_unavailable_here(_error(created)["detail"]["code"], _error(created)["detail"]["message"])
    ordered = [order["payload"].get("type") for order in page.orders if order.get("kind") == "single"]
    for tool in B2B_VERB_TOOLS:
        assert not results[tool].is_error, f"{tool}: {results[tool].content[0].text}"
    sent = {
        (o["payload"]["type"], o["payload"].get("enabled", o["payload"].get("role")))
        for o in page.orders
        if o.get("kind") == "single"
    }
    expected = {("link_session", True), ("link_session", False), ("link_role", "on_air"), ("link_role", "following")}
    assert expected <= sent, (
        f"if a verb tool sent the wrong bus order then join/leave/take over/follow lie: {sent} {ordered}"
    )
    engine.app.state.b2b_link_relay.stop()
    engine.app.state.b2b_pairing_service.shutdown()


def test_play_solo_and_rejoin_tools_follow_the_drop_policy() -> None:
    """b2b_play_solo / b2b_rejoin send exactly the effects link-drop-policy.ts declares, in order."""
    has_tools = {"b2b_play_solo", "b2b_rejoin"} <= set(B2B_HTTP_TOOLS) | set(B2B_VERB_TOOLS)
    assert has_tools == DROP_POLICY.exists(), (
        "link-drop-policy.ts has landed: add b2b_play_solo and b2b_rejoin tools mapped to its route or verb"
        if DROP_POLICY.exists()
        else "play solo / rejoin tools exist with no drop policy behind them"
    )
    policy = DROP_POLICY.read_text()

    def declared(transition: str) -> list[tuple[str, str]]:
        body = policy[policy.index(f"export function {transition}") :]
        effects = body[body.index("effects: [") : body.index("]", body.index("effects: ["))]
        return re.findall(r"type: '(link_session|link_role)', (?:enabled|role): '?(\w+)'?", effects)

    def sent(tool: str) -> list[tuple[str, str]]:
        verbs = [B2B_VERB_TOOLS[tool], *B2B_VERB_FOLLOW_UPS.get(tool, [])]
        return [(name, args[0]) for name, args in verbs]

    assert declared("playSoloTransition") == [("link_session", "false")], (
        "the policy's Play solo effects moved: re-read them"
    )
    assert sent("b2b_play_solo") == declared("playSoloTransition"), (
        "if b2b_play_solo sends other verbs than Play solo then the tool lies"
    )
    assert sent("b2b_rejoin") == declared("rejoinTransition"), (
        "if b2b_rejoin sends other verbs than Rejoin then the tool lies"
    )


@pytest.mark.requirement("B2BPAIR-07")
def test_accept_tool_names_this_laptops_own_invite_code(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the MCP accept tool reports anything but own_invite_code (and its sentence) for this laptop's own code [then] fail, [else stop]."""
    from apps.b2b_pairing import b2b_service

    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)
    monkeypatch.setenv("MDT_B2B_MDNS_TYPE", f"_odjt{secrets.token_hex(3)}._tcp")

    async def run() -> tuple[Any, Any]:
        async with mcp_support.session(mcp_support.stdio_params(engine.lock_path)) as session:
            invite = await session.call_tool("b2b_invite_create", {})
            if invite.is_error:
                return invite, None
            code = invite.structured_content["code"]
            try:
                return invite, await session.call_tool("b2b_invite_accept", {"code": code})
            finally:
                await session.call_tool("b2b_invite_cancel", {})

    invite, accepted = asyncio.run(run())
    if invite.is_error:  # no Bonjour advert here, so no invite to hold: B2BPAIR-09 names why
        detail = _error(invite)["detail"]
        assert_bonjour_unavailable_here(detail["code"], detail["message"])
        return
    assert accepted.is_error, "accepting your own code must be refused"
    error = _error(accepted)
    assert error["error"] == "own_invite_code" and error["status_code"] == 409, error
    assert error["detail"]["message"] == b2b_service.OWN_INVITE_CODE_MESSAGE
