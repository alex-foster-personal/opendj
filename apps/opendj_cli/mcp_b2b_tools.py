"""B2B Link MCP tools (B2BPAIR-04): every B2B panel action, one named tool each.

Agent parity, no logic of its own: each tool is a row in ``B2B_HTTP_TOOLS`` (the same HTTP
route the panel calls) or ``B2B_VERB_TOOLS`` (the same command-bus verb the panel's
buttons run through ``performance-ipc``). The AI sidebar and any MCP client therefore pair,
join, take over and shout exactly the way a person does.

Play solo / Rejoin (LINK-40..42, ``link-drop-policy.ts``) are the drop banner's two actions.
Their effects ARE bus verbs (``playSoloTransition`` sends ``link_session false``;
``rejoinTransition`` sends ``link_session true`` then ``link_role following``), and the page's
drop watch reads a LEAVE while held as Play solo and a JOIN while solo as Rejoin, so the tools
send exactly those verbs: ``B2B_VERB_TOOLS`` holds each tool's ordered verb list.

``command`` (the generic bus tool) is injected so a verb tool keeps its play gate and its
mirror-delta bookkeeping, and this module does not import the server that registers it.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import httpx

from apps.opendj_cli.mcp_sdk import MCPServer, ToolAnnotations, ToolError
from apps.opendj_cli.origin import EngineNotRunning, resolve_origin

REQUEST_TIMEOUT_S = 20.0  # accept browses Bonjour (~3 s) before the handshake
#: Internet pairing waits on relay round trips (nameplate, SPAKE2 legs, first Noise session).
INTERNET_TIMEOUT_S = 40.0
_SLOW_TOOLS = frozenset({"b2b_internet_invite", "b2b_internet_accept"})

#: tool name -> (method, path); ``{shout_id}`` is filled from the tool argument.
B2B_HTTP_TOOLS: dict[str, tuple[str, str]] = {
    "b2b_link_status": ("GET", "/api/v1/link/clock"),
    "b2b_continuity": ("GET", "/api/v1/link/continuity"),
    "b2b_pairing_status": ("GET", "/api/v1/b2b/pairing"),
    # B2BMCAST-05: is the network blocking Link / Nearby multicast (the panel's notice).
    "b2b_multicast": ("GET", "/api/v1/b2b/multicast"),
    # B2BRELAY-04: the Link relay (engaged, mode, clock offset / skew / RTT, phase error, last sync).
    "link_relay": ("GET", "/api/v1/link/relay"),
    # B2BROOM-01..03: who plays to the room, and this laptop's Speakers switch.
    "b2b_room": ("GET", "/api/v1/b2b/room"),
    "b2b_speakers_set": ("PUT", "/api/v1/b2b/speakers"),
    # B2BAUDIO-06: partner audio (the partner's master in this laptop's room, delay-matched).
    "b2b_partner_audio_status": ("GET", "/api/v1/b2b/partner-audio"),
    "b2b_partner_audio_send": ("PUT", "/api/v1/b2b/partner-audio"),
    "b2b_partner_audio_receive": ("PUT", "/api/v1/b2b/partner-audio"),
    "b2b_partner_audio_gain": ("PUT", "/api/v1/b2b/partner-audio"),
    # B2BBOOTH-18: the shared booth, one tool per route; every intent goes to the engine (S1b).
    "b2b_booth_state": ("GET", "/api/v1/b2b/booth"),
    "b2b_booth_start": ("POST", "/api/v1/b2b/booth/start"),
    "b2b_booth_open": ("POST", "/api/v1/b2b/booth/open"),
    "b2b_booth_close": ("DELETE", "/api/v1/b2b/booth"),
    "b2b_booth_op": ("POST", "/api/v1/b2b/booth/intent"),
    "b2b_booth_grab": ("POST", "/api/v1/b2b/booth/intent"),
    "b2b_booth_release": ("POST", "/api/v1/b2b/booth/intent"),
    "b2b_booth_answer": ("POST", "/api/v1/b2b/booth/intent"),
    "b2b_booth_control": ("POST", "/api/v1/b2b/booth/intent"),
    "b2b_booth_settings": ("PUT", "/api/v1/b2b/booth/settings"),
    "b2b_booth_log": ("GET", "/api/v1/b2b/booth/log"),
    # B2BBOOTH-98: the page tap's drains (read for the real-Mac report; cleared before a run).
    "b2b_booth_quality": ("GET", "/api/v1/b2b/booth/quality"),
    "b2b_booth_quality_clear": ("DELETE", "/api/v1/b2b/booth/quality"),
    # LINK-11 parity: propose a session tempo to Link (this laptop leads), as the page's ON AIR does.
    "b2b_link_tempo": ("POST", "/api/v1/link/tempo"),
    "b2b_invite_create": ("POST", "/api/v1/b2b/invite"),
    "b2b_invite_cancel": ("DELETE", "/api/v1/b2b/invite"),
    "b2b_invite_accept": ("POST", "/api/v1/b2b/accept"),
    "b2b_pairing_forget": ("DELETE", "/api/v1/b2b/pairing"),
    # B2BNET-11/12: pair over the internet through the relay (the panel's "Pair over the internet").
    "b2b_internet_status": ("GET", "/api/v1/b2b/internet"),
    "b2b_internet_invite": ("POST", "/api/v1/b2b/internet/invite"),
    "b2b_internet_cancel": ("DELETE", "/api/v1/b2b/internet/invite"),
    "b2b_internet_accept": ("POST", "/api/v1/b2b/internet/accept"),
    "b2b_internet_forget": ("DELETE", "/api/v1/b2b/internet/pairing"),
    "b2b_peer_now_playing": ("GET", "/api/v1/b2b/peer/now-playing"),
    "b2b_shouts": ("GET", "/api/v1/b2b/shouts"),
    "b2b_shout_send": ("POST", "/api/v1/b2b/shout"),
    "b2b_shout_reply": ("POST", "/api/v1/b2b/shout/{shout_id}/reply"),
    # B2BCURSOR-01..03: the other DJ's cursor (as the overlay reads it) and this laptop's own send.
    "b2b_cursor_peer": ("GET", "/api/v1/b2b/cursor/peer"),
    "b2b_cursor_send": ("POST", "/api/v1/b2b/cursor"),
    "b2b_demo_status": ("GET", "/api/v1/b2b/demo"),
    "b2b_demo_start": ("POST", "/api/v1/b2b/demo"),
    "b2b_demo_stop": ("POST", "/api/v1/b2b/demo"),
}
#: tool name -> (catalog verb, args): the B2B panel's JOIN / LEAVE / Take over / Follow.
B2B_VERB_TOOLS: dict[str, tuple[str, list[str]]] = {
    "b2b_link_join": ("link_session", ["true"]),
    "b2b_link_leave": ("link_session", ["false"]),
    "b2b_take_over": ("link_role", ["on_air"]),
    "b2b_follow": ("link_role", ["following"]),
    # LINK-41/42: the drop banner's actions, the same effects link-drop-policy.ts sends.
    "b2b_play_solo": ("link_session", ["false"]),
    "b2b_rejoin": ("link_session", ["true"]),
}
#: Verbs a tool sends AFTER its ``B2B_VERB_TOOLS`` row, in order (Rejoin then FOLLOWS).
B2B_VERB_FOLLOW_UPS: dict[str, list[tuple[str, list[str]]]] = {
    "b2b_rejoin": [("link_role", ["following"])],
}

_READ_ONLY = ToolAnnotations(read_only_hint=True)
_MUTATING = ToolAnnotations(read_only_hint=False)


class _Route:
    """Calls a ``B2B_HTTP_TOOLS`` row on the running engine; engine errors become tool errors."""

    def __init__(
        self,
        lock_path: Callable[[], Path | None],
        tool_error: Callable[[dict[str, Any]], ToolError],
        engine_not_running: Callable[[EngineNotRunning], ToolError],
    ) -> None:
        self._lock_path = lock_path
        self._tool_error = tool_error
        self._engine_not_running = engine_not_running

    def __call__(
        self, tool: str, body: dict[str, Any] | None = None, query: str = "", **path_args: str
    ) -> dict[str, Any]:
        method, path = B2B_HTTP_TOOLS[tool]
        try:
            origin = resolve_origin(self._lock_path())
        except EngineNotRunning as error:
            raise self._engine_not_running(error) from error
        try:
            response = httpx.request(
                method,
                f"{origin.base_url}{path.format(**path_args)}{query}",
                json=body,
                timeout=INTERNET_TIMEOUT_S if tool in _SLOW_TOOLS else REQUEST_TIMEOUT_S,
            )
        except httpx.HTTPError as error:
            raise self._tool_error({"error": "request_failed", "message": str(error)}) from error
        try:
            payload: Any = response.json()
        except ValueError:
            payload = {"raw": response.text[:500]}
        if not response.is_success:
            detail = payload.get("detail") if isinstance(payload, dict) else None
            code = detail.get("code") if isinstance(detail, dict) else None
            raise self._tool_error(
                {
                    "error": code or "upstream_error",
                    "status_code": response.status_code,
                    "route": f"{method} {path}",
                    "detail": detail if detail is not None else payload,
                }
            )
        return payload if isinstance(payload, dict) else {"body": payload}


def register_b2b_tools(
    server: MCPServer,
    *,
    lock_path: Callable[[], Path | None],
    tool_error: Callable[[dict[str, Any]], ToolError],
    engine_not_running: Callable[[EngineNotRunning], ToolError],
    command: Callable[..., dict[str, Any]],
) -> None:
    """Register every B2B Link tool on ``server``."""
    route = _Route(lock_path, tool_error, engine_not_running)
    _register_pairing_tools(server, route)
    _register_internet_tools(server, route)
    _register_peer_and_shout_tools(server, route)
    _register_session_tools(server, route, command)
    _register_partner_audio_tools(server, route)
    _register_booth_tools(server, route)


def _register_partner_audio_tools(server: MCPServer, http: _Route) -> None:
    """B2BAUDIO-06: the LINK panel's PARTNER AUDIO control, one tool per action."""

    @server.tool(annotations=_READ_ONLY)
    def b2b_partner_audio_status() -> dict[str, Any]:
        """Partner audio: intent (send, receive, gain) and what the page applied: receiving?, the
        stream's one-way latency (ms), the delay applied to this laptop's own room output to match
        it (ms), packet loss (%), reconnects, and the send side's state and bitrate."""
        return http("b2b_partner_audio_status")

    @server.tool(annotations=_MUTATING)
    def b2b_partner_audio_send(on: bool) -> dict[str, Any]:
        """Start (on=true) or stop serving this laptop's master to the paired partner. On by default:
        the stream only flows while the partner is receiving."""
        return http("b2b_partner_audio_send", {"send": on})

    @server.tool(annotations=_MUTATING)
    def b2b_partner_audio_receive(on: bool) -> dict[str, Any]:
        """Start (on=true) or stop playing the paired partner's master into this laptop's room output
        (never the headphone cue). While on, this laptop's own room output is delayed by the
        measured stream latency so both land together; off ramps it back to 0."""
        return http("b2b_partner_audio_receive", {"receive": on})

    @server.tool(annotations=_MUTATING)
    def b2b_partner_audio_gain(gain: float) -> dict[str, Any]:
        """Set the partner stream's gain, linear 0..2 (1 = as sent, 2 = +6 dB)."""
        return http("b2b_partner_audio_gain", {"gain": gain})


def _register_pairing_tools(server: MCPServer, http: _Route) -> None:
    @server.tool(annotations=_READ_ONLY)
    def b2b_pairing_status() -> dict[str, Any]:
        """Paired laptop (label, role, since), the network path to it, any open invite (code, tries left),
        and peer_state: connected, searching (the partner stopped answering and is being looked for) or
        readdressed (found and proven at a new address), with peer_address and peer_previous_address."""
        return http("b2b_pairing_status")

    @server.tool(annotations=_READ_ONLY)
    def b2b_multicast() -> dict[str, Any]:
        """Is the network blocking the multicast Link and Nearby need? Link and Nearby verdicts
        (multicast_blocked only after the hold, with the partner answering and its Link on;
        unknown when unmeasurable), the evidence, and the panel message with its fixes."""
        return http("b2b_multicast")

    @server.tool(annotations=_MUTATING)
    def b2b_link_tempo(bpm: float) -> dict[str, Any]:
        """Propose ``bpm`` as the Link session tempo (20..999) from this laptop, the same call the
        ON AIR page makes. Needs Link joined; the answer is the Link status after the proposal."""
        return http("b2b_link_tempo", body={"bpm": bpm})

    @server.tool(annotations=_READ_ONLY)
    def link_relay() -> dict[str, Any]:
        """The Link relay: engaged only while the network blocks Link multicast between paired laptops
        (stands down the moment Link sees a peer). Mode (lead / follow), the clock estimate
        (offset, skew, round trip), the follower's bar-phase error and the age of the last sync."""
        return http("link_relay")

    @server.tool(annotations=_READ_ONLY)
    def b2b_room() -> dict[str, Any]:
        """Which laptop plays to the room: this_laptop, their_laptop, both (double audio), none (silent
        room) or unknown, with each side's Speakers state and a warning on both and none."""
        return http("b2b_room")

    @server.tool(annotations=_MUTATING)
    def b2b_speakers_set(speakers_on: bool) -> dict[str, Any]:
        """Turn this laptop's room output (Speakers) on or off. Only the room path is silenced: the
        headphone CUE/MIX keeps hearing master. The page applies it within about a second."""
        return http("b2b_speakers_set", {"speakers_on": speakers_on})

    @server.tool(annotations=_MUTATING)
    def b2b_invite_create() -> dict[str, Any]:
        """Open an invite: returns a short code (like K7Q-4MX) the other DJ types into Accept. No timer (used, cancelled or 5 wrong tries)."""
        return http("b2b_invite_create")

    @server.tool(annotations=_MUTATING)
    def b2b_invite_cancel() -> dict[str, Any]:
        """Cancel the open invite so its code stops working."""
        return http("b2b_invite_cancel")

    @server.tool(annotations=_MUTATING)
    def b2b_invite_accept(code: str, address: str | None = None) -> dict[str, Any]:
        """Pair with the laptop showing ``code`` on the same network (Wi-Fi, wired or Thunderbolt cable).
        ``address`` (``host:port``, the other laptop's pairing door) skips the Bonjour search, for a
        VPN such as Tailscale. This laptop's own open invite code is refused as ``own_invite_code``."""
        return http("b2b_invite_accept", {"code": code} if address is None else {"code": code, "address": address})

    @server.tool(annotations=_MUTATING)
    def b2b_pairing_forget() -> dict[str, Any]:
        """Forget the paired laptop on this side: deletes the stored token; pair again with a new invite."""
        return http("b2b_pairing_forget")


def _register_internet_tools(server: MCPServer, http: _Route) -> None:
    @server.tool(annotations=_READ_ONLY)
    def b2b_internet_status() -> dict[str, Any]:
        """Internet pairing state, named (unconfigured, idle, inviting, expired, burned, connecting,
        waiting_for_partner, connected, relay_unreachable) with its reason, the open code and its expiry."""
        return http("b2b_internet_status")

    @server.tool(annotations=_MUTATING)
    def b2b_internet_invite() -> dict[str, Any]:
        """Make an internet code (like 12-K7Q-4MX) for a DJ on another network; it expires after 12 h."""
        return http("b2b_internet_invite")

    @server.tool(annotations=_MUTATING)
    def b2b_internet_cancel() -> dict[str, Any]:
        """Close the open internet code on the relay."""
        return http("b2b_internet_cancel")

    @server.tool(annotations=_MUTATING)
    def b2b_internet_accept(code: str) -> dict[str, Any]:
        """Pair over the internet with the other DJ's code (like 12-K7Q-4MX), through the relay."""
        return http("b2b_internet_accept", {"code": code})

    @server.tool(annotations=_MUTATING)
    def b2b_internet_forget() -> dict[str, Any]:
        """Forget the internet partner on this laptop; the next link needs a new code."""
        return http("b2b_internet_forget")


def _register_peer_and_shout_tools(server: MCPServer, http: _Route) -> None:
    @server.tool(annotations=_READ_ONLY)
    def b2b_peer_now_playing(with_overview: bool = False) -> dict[str, Any]:
        """What the paired laptop is playing (the PEER row): decks, keys, BPM, time left, mix."""
        return http("b2b_peer_now_playing", query=f"?with_overview={int(with_overview)}")

    @server.tool(annotations=_READ_ONLY)
    def b2b_shouts() -> dict[str, Any]:
        """Shout presets and the last shouts each way, with replies."""
        return http("b2b_shouts")

    @server.tool(annotations=_MUTATING)
    def b2b_shout_send(preset_id: str, stable_id: str | None = None, text: str | None = None) -> dict[str, Any]:
        """Send a shout preset to the paired laptop (``b2b_shouts`` lists presets); ``stable_id`` attaches a track.
        TEMPORARY: ``preset_id="free_text"`` with ``text`` (up to 80 characters) sends free text."""
        body: dict[str, Any] = {"preset_id": preset_id}
        if stable_id is not None:
            body["stable_id"] = stable_id
        if text is not None:
            body["text"] = text
        return http("b2b_shout_send", body)

    @server.tool(annotations=_MUTATING)
    def b2b_shout_reply(shout_id: str, reply: Literal["up", "wait", "down", "dismiss"]) -> dict[str, Any]:
        """Answer an incoming shout: up, wait (1 sec), down, or dismiss."""
        return http("b2b_shout_reply", {"reply": reply}, shout_id=shout_id)

    @server.tool(annotations=_READ_ONLY)
    def b2b_cursor_peer() -> dict[str, Any]:
        """The other DJ's latest mouse cursor (B2BCURSOR): anchor region + fractions, visible, age_ms, round trip."""
        return http("b2b_cursor_peer")

    @server.tool(annotations=_MUTATING)
    def b2b_cursor_send(
        anchor: str, fx: float, fy: float, vx: float, vy: float, visible: bool = True
    ) -> dict[str, Any]:
        """Set this laptop's cursor as the other DJ will see it: ``anchor`` is deck-1..4, mixer, browser, topbar or
        viewport; (fx, fy) is the fraction across that region, (vx, vy) across the window. At most 25 per second."""
        return http("b2b_cursor_send", {"anchor": anchor, "fx": fx, "fy": fy, "vx": vx, "vy": vy, "visible": visible})

    @server.tool(annotations=_READ_ONLY)
    def b2b_demo_status() -> dict[str, Any]:
        """The B2B demo partner (B2BDEMO): active, where its script is, what comes next, its events."""
        return http("b2b_demo_status")

    @server.tool(annotations=_MUTATING)
    def b2b_demo_start(speed: float = 1.0, start_at_s: float = 0.0, leave_active: bool = False) -> dict[str, Any]:
        """Start the DEMO partner ("Try a demo"): a scripted demo DJ on simulated Link, labelled DEMO everywhere.
        ``speed`` 0.25..20 runs the 135 s script faster; ``start_at_s`` starts part-way (90 = the connection drop).
        A live Link session is refused ``live_session`` naming what is active (``detail.active``); ``leave_active``
        is "Leave and start demo": the demo disconnects Link and the paired partner (never forgets it) and
        b2b_demo_stop restores both."""
        return http(
            "b2b_demo_start",
            {"action": "start", "speed": speed, "start_at_s": start_at_s, "leave_active": leave_active},
        )

    @server.tool(annotations=_MUTATING)
    def b2b_demo_stop() -> dict[str, Any]:
        """Exit the demo: restores the peer config, shout history, role and Link join from before it."""
        return http("b2b_demo_stop", {"action": "stop"})


def _register_session_tools(server: MCPServer, http: _Route, command: Callable[..., dict[str, Any]]) -> None:
    def verb(tool: str) -> dict[str, Any]:
        name, args = B2B_VERB_TOOLS[tool]
        result = command(verb=name, args=list(args))
        for follow_name, follow_args in B2B_VERB_FOLLOW_UPS.get(tool, []):
            result = command(verb=follow_name, args=list(follow_args))
        return result

    @server.tool(annotations=_READ_ONLY)
    def b2b_link_status() -> dict[str, Any]:
        """B2B Link state: joined (enabled/connected), peers, tempo, beat, phase and this laptop's role."""
        return http("b2b_link_status")

    @server.tool(annotations=_READ_ONLY)
    def b2b_continuity(since_seq: int = 0, limit: int = 5000) -> dict[str, Any]:
        """B2B continuity samples (B2BSLO-05) this laptop's page recorded while a session ran: phase errors,
        tempo proposed/seen/applied, drop phases and audible gaps, each with ``seq`` and Link host time.
        ``since_seq=0`` reads from the oldest kept; page with ``next_since_seq``. ``missed`` counts evicted
        rows, ``dropped_by_pages`` what the page itself lost; ``summary`` is the SLO scorer over the window."""
        return http("b2b_continuity", query=f"?since_seq={since_seq}&limit={limit}")

    @server.tool(annotations=_MUTATING)
    def b2b_link_join() -> dict[str, Any]:
        """JOIN B2B Link: joins Link if needed and shares tempo AND bar with the other laptop."""
        return verb("b2b_link_join")

    @server.tool(annotations=_MUTATING)
    def b2b_link_leave() -> dict[str, Any]:
        """LEAVE B2B Link: stops the shared session and leaves Link."""
        return verb("b2b_link_leave")

    @server.tool(annotations=_MUTATING)
    def b2b_take_over() -> dict[str, Any]:
        """Take over (ON AIR): the session follows this laptop's master deck and its bar 1."""
        return verb("b2b_take_over")

    @server.tool(annotations=_MUTATING)
    def b2b_follow() -> dict[str, Any]:
        """Follow: drop to FOLLOWING and lock to the other laptop's tempo and bar."""
        return verb("b2b_follow")

    @server.tool(annotations=_MUTATING)
    def b2b_play_solo() -> dict[str, Any]:
        """Play solo (the drop banner, while the tempo is held): leave Link and keep this laptop's tempo."""
        return verb("b2b_play_solo")

    @server.tool(annotations=_MUTATING)
    def b2b_rejoin() -> dict[str, Any]:
        """Rejoin (the drop banner, after Play solo): join Link again and FOLLOW the shared beat."""
        return verb("b2b_rejoin")


BoothUnit = Literal[
    "deck:1", "deck:2", "deck:3", "deck:4", "strip:1", "strip:2", "strip:3", "strip:4", "xfader", "master"
]


def _register_booth_tools(server: MCPServer, http: _Route) -> None:
    """B2BBOOTH-18: the shared booth (BOOTH-CONTRACT.md), the same routes the page and CLI use."""

    @server.tool(annotations=_READ_ONLY)
    def b2b_booth_state() -> dict[str, Any]:
        """The shared booth: state, epoch, this laptop's side and role (audio | control), seq,
        settings, every unit's holder, turn lock and lease, decks, counters."""
        return http("b2b_booth_state")

    @server.tool(annotations=_MUTATING)
    def b2b_booth_start(audio_laptop: Literal["this", "partner"] = "this") -> dict[str, Any]:
        """B2BBOOTH-121, "Start shared booth": open this laptop's side and invite the paired partner to open
        theirs, in one call from either laptop; the audio laptop (the room) is this one unless "partner"."""
        return http("b2b_booth_start", {"audio_laptop": audio_laptop})

    @server.tool(annotations=_MUTATING)
    def b2b_booth_open(side: Literal["inviter", "joiner"] | None = None) -> dict[str, Any]:
        """Open the booth as the inviter (new epoch) or join it; side defaults to the pairing role."""
        return http("b2b_booth_open", {} if side is None else {"side": side})

    @server.tool(annotations=_MUTATING)
    def b2b_booth_close() -> dict[str, Any]:
        """End the booth (it ends on both laptops) and close it on this laptop."""
        return http("b2b_booth_close")

    @server.tool(annotations=_MUTATING)
    def b2b_booth_op(op: dict[str, Any]) -> dict[str, Any]:
        """One booth op (BOOTH-CONTRACT.md "Messages") as an intent to this laptop's engine, which
        decides: e.g. {"op": "loop_off", "deck": 3}. A refusal is an error naming the engine's reason."""
        return http("b2b_booth_op", {"kind": "op", "op": op})

    @server.tool(annotations=_MUTATING)
    def b2b_booth_grab(unit: BoothUnit) -> dict[str, Any]:
        """Grab a deck or mixer unit (granted when unheld, lapsed, yielded or after 1 s of holder silence)."""
        return http("b2b_booth_grab", {"kind": "op", "op": {"op": "grab", "unit": unit, "phase": "ask"}})

    @server.tool(annotations=_MUTATING)
    def b2b_booth_release(unit: BoothUnit) -> dict[str, Any]:
        """Release a unit this laptop holds (anyone may grab it at once)."""
        return http("b2b_booth_release", {"kind": "op", "op": {"op": "release", "unit": unit}})

    @server.tool(annotations=_MUTATING)
    def b2b_booth_answer(unit: BoothUnit, answer: Literal["yield", "refuse"]) -> dict[str, Any]:
        """Answer the partner's grab of a unit this laptop holds: yield it now, or refuse within 1 s."""
        return http("b2b_booth_answer", {"kind": "op", "op": {"op": answer, "unit": unit}})

    @server.tool(annotations=_MUTATING)
    def b2b_booth_control(unit: BoothUnit, ctl: str, value: float) -> dict[str, Any]:
        """Move a continuous control on a unit this laptop holds (tempo, pitch_bend, jog, trim,
        eq.low|mid|high, filter, fader, xfader, master_gain, fx.<slot>.on|amount); newest wins."""
        return http("b2b_booth_control", {"kind": "control", "unit": unit, "ctl": ctl, "value": value})

    @server.tool(annotations=_MUTATING)
    def b2b_booth_settings(
        lock_half_on_turn: bool | None = None,
        audio_laptop: Literal["inviter", "joiner"] | None = None,
        two_outputs: bool | None = None,
    ) -> dict[str, Any]:
        """Change this DJ's lock-my-half-on-my-turn, which laptop is the audio laptop, or two outputs mode."""
        body = {"lock_half_on_turn": lock_half_on_turn, "audio_laptop": audio_laptop, "two_outputs": two_outputs}
        return http("b2b_booth_settings", {k: v for k, v in body.items() if v is not None})

    @server.tool(annotations=_READ_ONLY)
    def b2b_booth_log(since: int = 0) -> dict[str, Any]:
        """The committed booth log of this epoch, after seq ``since``."""
        return http("b2b_booth_log", query=f"?since={int(since)}")

    _register_booth_quality_tools(server, http)


def _register_booth_quality_tools(server: MCPServer, http: _Route) -> None:
    """B2BBOOTH-98: the quality tap's ring, the same route the page posts to and the report reads."""

    @server.tool(annotations=_READ_ONLY)
    def b2b_booth_quality() -> dict[str, Any]:
        """B2BBOOTH-98: the quality tap drains this laptop's page posted (``?booth_quality=1``), merged,
        with ``ring`` (posts kept, bytes, evicted); what ``scripts.booth_alignment_report real`` reads."""
        return http("b2b_booth_quality")

    @server.tool(annotations=_MUTATING)
    def b2b_booth_quality_clear() -> dict[str, Any]:
        """B2BBOOTH-98: empty the quality ring before a measured run."""
        return http("b2b_booth_quality_clear")
