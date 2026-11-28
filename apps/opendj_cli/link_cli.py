"""``opendj link_clock``: LINK-12 HTTP parity for the B2B panel's status readout.

``opendj link_transports``: LINK-32 parity for the B2B panel's transport list,
``GET /api/v1/link/transports``.

``opendj link_continuity [since=N] [limit=M]``: B2BSLO-05 parity for the continuity recorder,
``GET /api/v1/link/continuity`` (the same document as MCP ``b2b_continuity``).
``opendj b2b_multicast``: B2BMCAST-05 parity for the B2B panel's "network is blocking Link"
notice, ``GET /api/v1/b2b/multicast``.

``opendj link_relay``: B2BRELAY-04 parity for the Link relay's status (engaged, mode, offset,
round trip, skew, phase error, last sync), ``GET /api/v1/link/relay``.

``opendj b2b_peer``: LINK-26 parity for the PEER row, ``GET /api/v1/b2b/peer/now-playing``.

``opendj b2b_pair``: B2BPAIR-01..03 parity for the pairing card (status, invite, cancel,
accept <code>, forget over ``/api/v1/b2b/{pairing,invite,accept}``).

``opendj b2b_internet``: B2BNET-02..05 parity for pairing over the internet relay (status,
invite, cancel, accept <code>, door GET|POST <path> [json body], forget over ``/api/v1/b2b/internet*``).

``opendj b2b_demo``: B2BDEMO-04 parity for the "Try a demo" button (start [speed=X]
[start-at=S], stop, status over ``/api/v1/b2b/demo``).

``opendj b2b_shout``: LINK-29..31 parity for the shout button and bubbles (list,
presets, send, reply, ack over ``/api/v1/b2b/shout*``).

``opendj b2b_partner_audio [send on|off | receive on|off | gain X]``: B2BAUDIO-06 parity for the LINK
panel's PARTNER AUDIO control (``GET``/``PUT /api/v1/b2b/partner-audio``).

``opendj b2b_room [speakers on|off]``: B2BROOM-01..03 parity for the LINK panel's Speakers switch
and its "Room:" line (``GET /api/v1/b2b/room``, ``PUT /api/v1/b2b/speakers``).

``opendj b2b_cursor``: B2BCURSOR-01..03 parity for the peer cursor overlay (``peer`` reads the
other DJ's latest cursor, ``own`` this engine's slot, ``send`` posts one position).

Reaches ``GET /api/v1/link/clock``. The role switch is NOT here: ``opendj link_role
on_air|following`` is the command-bus verb in catalog.py, which runs the page's
``setLinkRole`` (it POSTs ``/api/v1/link/role`` AND forces the timeline on Take
over), so the CLI and the panel's buttons are one code path.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli import EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.api_cli import UsageError, exit_for_status, resolve_backend_base_url
from apps.opendj_cli.origin import EngineNotRunning

CLOCK_PATH = "/api/v1/link/clock"
PEER_PATH = "/api/v1/b2b/peer/now-playing"
TRANSPORTS_PATH = "/api/v1/link/transports"
CONTINUITY_PATH = "/api/v1/link/continuity"
MULTICAST_PATH = "/api/v1/b2b/multicast"
RELAY_PATH = "/api/v1/link/relay"
ROOM_PATH = "/api/v1/b2b/room"
SPEAKERS_PATH = "/api/v1/b2b/speakers"
PARTNER_AUDIO_PATH = "/api/v1/b2b/partner-audio"
REQUEST_TIMEOUT_S = 3.0
#: B2BPAIR-05: accept browses Bonjour (about 3 s, a good accept took 3.2 s) before the handshake,
#: and invite starts a Bonjour advertisement, so those two wait as long as the MCP tools do.
PAIRING_NETWORK_TIMEOUT_S = 20.0


def _fail(as_json: bool, code: str, message: str, exit_code: int) -> int:
    if as_json:
        print(
            json.dumps({"error": {"code": code, "message": message}, "exit_code": exit_code}, indent=2, sort_keys=True)
        )
    else:
        print(f"opendj: {message}", file=sys.stderr)
    return exit_code


def _call(
    method: str,
    path: str,
    body: dict[str, Any] | None,
    *,
    as_json: bool,
    lock: Path | None,
    timeout_s: float = REQUEST_TIMEOUT_S,
) -> int:
    try:
        target = resolve_backend_base_url(lock_path=lock)
    except (UsageError, EngineNotRunning) as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    url = f"{target.base_url.rstrip('/')}{path}"
    try:
        with httpx.Client(timeout=timeout_s) as client:
            response = client.request(method, url, json=body)
    except httpx.HTTPError as error:
        return _fail(as_json, "request_failed", str(error), EXIT_FAILED)
    try:
        payload: Any = response.json()
    except json.JSONDecodeError:
        payload = {"raw": response.text}
    if as_json or response.status_code >= 300 or not isinstance(payload, dict):
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        _print_payload(path, payload)
    return exit_for_status(response.status_code)


def _printer_for(path: str) -> Callable[[dict[str, Any]], None] | None:
    """The human formatter for a route's 2xx answer; None = the generic Link status lines."""
    exact: dict[str, Callable[[dict[str, Any]], None]] = {
        TRANSPORTS_PATH: _print_transports,
        MULTICAST_PATH: _print_multicast,
        RELAY_PATH: _print_relay,
        ROOM_PATH: _print_room,
        SPEAKERS_PATH: _print_room,
        PARTNER_AUDIO_PATH: _print_partner_audio,
        PAIRING_PATH: _print_pairing,
        "/api/v1/b2b/accept": _print_pairing,
        "/api/v1/b2b/invite": _print_pairing,
    }
    if path in exact:
        return exact[path]
    prefixes: list[tuple[str, Callable[[dict[str, Any]], None]]] = [
        (PEER_PATH, _print_peer),
        (CONTINUITY_PATH, _print_continuity),
        ("/api/v1/b2b/shout", _print_shout),
        ("/api/v1/b2b/cursor", _print_cursor),
    ]
    if path.startswith(INTERNET_PATH) and path != f"{INTERNET_PATH}/door":
        return _print_internet
    return next((printer for prefix, printer in prefixes if path.startswith(prefix)), None)


def _print_payload(path: str, payload: dict[str, Any]) -> None:
    """Human output for a 2xx answer, chosen by the route that produced it."""
    printer = _printer_for(path)
    if printer is not None:
        printer(payload)
    else:
        for key in ("role", "connected", "peers", "bpm", "beat", "phase", "link_now_us", "carabiner", "error"):
            print(f"{key}: {payload.get(key)}")


def _knob(value: Any) -> str:
    """A 0..1 mix value as printed by the CLI; ``--`` when the peer did not report it."""
    return "--" if not isinstance(value, (int, float)) or isinstance(value, bool) else f"{value:.2f}"


def _print_peer(payload: dict[str, Any]) -> None:
    """LINK-26 and B2BDECKS-03: the same per-deck snapshot the THEIR DECKS tab shows."""
    peer = payload.get("peer") or {}
    link = peer.get("link") or {}
    print(
        f"peer: {peer.get('machine')} at {payload.get('peer_url')} (rtt {payload.get('rtt_ms')} ms, "
        f"mirror age {peer.get('mirror_age_ms')} ms, stale {peer.get('stale')})"
    )
    fx = peer.get("master_fx")
    fx_text = (
        "--"
        if fx is None
        else "off in build"
        if fx == []
        else ", ".join(f"{x.get('name')} {'ON' if x.get('on') else 'off'}" for x in fx)
    )
    room = peer.get("room")
    speakers = "--" if not isinstance(room, dict) else "on" if room.get("speakers_on") else "off"
    print(
        f"  crossfader {_knob(peer.get('crossfader'))} | master FX {fx_text} | role {link.get('role') or '--'} "
        f"| speakers {speakers}"
    )
    for deck in peer.get("decks") or []:
        eq = deck.get("eq") or {}
        print(
            f"  deck {deck.get('deck')}: {'playing' if deck.get('playing') else 'paused'}"
            f"{' MASTER' if deck.get('is_master') else ''} "
            f"{deck.get('title')} - {deck.get('artist')} | {deck.get('key_camelot')} ({deck.get('key_musical')}) "
            f"| {deck.get('current_bpm')} BPM | {deck.get('position_s')} / {deck.get('duration_s')} s "
            f"| beat {deck.get('beat')}"
        )
        print(
            f"    eq hi {_knob(eq.get('high'))} mid {_knob(eq.get('mid'))} low {_knob(eq.get('low'))} "
            f"| filter {_knob(deck.get('filter'))} | fader {_knob(deck.get('fader'))} "
            f"| xf side {deck.get('crossfader_assign') or '--'} | level {_knob(deck.get('level'))}"
        )


def _print_transports(payload: dict[str, Any]) -> None:
    for row in payload.get("transports") or []:
        rtt = ""
        if row.get("rtt_ms") is not None:
            rtt = f", peer rtt p50 {row.get('rtt_ms')} ms p90 {row.get('rtt_p90_ms')} ms n={row.get('rtt_samples')}"
        devices = ",".join(i.get("device", "?") for i in row.get("interfaces") or []) or "-"
        print(
            f"{row.get('id')}: {'available' if row.get('available') else 'not available'}, "
            f"peer channel {row.get('peer_channel')}, link {row.get('link')}{rtt} [{devices}]"
        )
    print(f"peer: {(payload.get('peer') or {}).get('reason')}")
    print(f"link: {(payload.get('link_reach') or {}).get('reason')}")
    for warning in payload.get("warnings") or []:
        print(f"[{str(warning.get('severity')).upper()}] {warning.get('text')}")


def _print_multicast(payload: dict[str, Any]) -> None:
    channel = payload.get("peer_channel") or {}
    print(f"peer channel: {channel.get('state')} ({channel.get('reason')})")
    for name in ("link", "nearby"):
        verdict = payload.get(name) or {}
        held = (
            f", for {verdict.get('for_s')} s of hold {payload.get('hold_s')} s"
            if verdict.get("for_s") is not None
            else ""
        )
        print(f"{name}: {verdict.get('state')}{held}: {verdict.get('reason')}")
    message = payload.get("message")
    if message:
        print(f"[{str(message.get('severity')).upper()}] {message.get('headline')}: {message.get('text')}")
        for fix in message.get("fixes") or []:
            print(f"  - {fix}")


def _print_relay(payload: dict[str, Any]) -> None:
    state = "ENGAGED" if payload.get("engaged") else "idle"
    print(f"relay: {state}, mode {payload.get('mode')}, sync {payload.get('sync')}: {payload.get('reason')}")
    verdict = payload.get("verdict") or {}
    print(f"multicast verdict: {verdict.get('state')} ({verdict.get('age_s')} s ago)")
    clock = payload.get("clock")
    if clock:
        print(
            f"clock: offset {clock.get('offset_ms')} ms (applied {clock.get('applied_offset_ms')} ms), "
            f"skew {clock.get('skew_ppm')} ppm, rtt {clock.get('rtt_ms')} ms (min {clock.get('rtt_min_ms')}), "
            f"{clock.get('samples')} samples"
        )
    print(f"phase error: {payload.get('phase_error_ms')} ms, last sync {payload.get('last_sync_age_s')} s ago")
    if payload.get("last_error"):
        print(f"[WARN] {payload.get('last_error')}")


def run_relay(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj link_relay``: is the Link relay carrying tempo and timeline, and how well."""
    if rest:
        return _fail(as_json, "usage", f"link_relay takes no arguments, got {rest[0]!r}", EXIT_FAILED)
    return _call("GET", RELAY_PATH, None, as_json=as_json, lock=lock)


def run_multicast(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj b2b_multicast``: is the network blocking the multicast Link and Nearby need."""
    if rest:
        return _fail(as_json, "usage", f"b2b_multicast takes no arguments, got {rest[0]!r}", EXIT_FAILED)
    return _call("GET", MULTICAST_PATH, None, as_json=as_json, lock=lock)


def run_transports(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj link_transports``: possible Link paths and which one reaches the peer."""
    if rest:
        return _fail(as_json, "usage", f"link_transports takes no arguments, got {rest[0]!r}", EXIT_FAILED)
    return _call("GET", TRANSPORTS_PATH, None, as_json=as_json, lock=lock)


def _print_shout(payload: dict[str, Any]) -> None:
    if "incoming" not in payload:  # a send / reply / ack answer
        print(json.dumps(payload, indent=2, sort_keys=True))
        return
    peer = payload.get("peer") or {}
    print(
        f"me: {payload.get('machine')}  peer: {payload.get('peer_machine')} at {peer.get('url')} "
        f"(reachable {peer.get('reachable')}{', ' + str(peer.get('code')) if peer.get('code') else ''})"
    )
    print("presets: " + ", ".join(f"{p['id']}={p['text']!r}" for p in payload.get("presets") or []))
    for label, key in (("incoming", "incoming"), ("outgoing", "outgoing")):
        for s in payload.get(key) or []:
            track = s.get("track") or {}
            extra = (
                f" [{track.get('title')} - {track.get('artist')} | {track.get('key_camelot')} | {track.get('bpm')} BPM]"
                if track
                else ""
            )
            print(f"  {label} {s['id']}: {s['text']}{extra} reply={s.get('reply')} open={s.get('open')}")


def _print_continuity(payload: dict[str, Any]) -> None:
    summary = payload.get("summary") or {}
    phase = summary.get("phase_error_following_ms") or {}
    print(
        f"seq_head: {payload.get('seq_head')} oldest_seq: {payload.get('oldest_seq')} "
        f"next_since_seq: {payload.get('next_since_seq')} missed: {payload.get('missed')} evicted: {payload.get('evicted')}"
    )
    print(f"dropped_by_pages: {payload.get('dropped_by_pages')}")
    print(f"counts: {payload.get('counts')}")
    print(
        f"phase |error| FOLLOWING ms: n={phase.get('n')} p50={phase.get('p50')} p95={phase.get('p95')} "
        f"max={phase.get('max')} (p95 max {summary.get('phase_error_p95_max_ms')})"
    )
    print(f"gaps: {summary.get('gaps')} {summary.get('gaps_by_perf_kind')}")
    print(f"tempo samples: {summary.get('tempo_samples')}")


CONTINUITY_USAGE = "link_continuity [since=<seq, default 0 = oldest kept>] [limit=<1..100000, default 1000>]"
_CONTINUITY_KEYS = {"since": "since_seq", "limit": "limit"}


def run_continuity(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj link_continuity [since=N] [limit=M]``: B2BSLO-05 parity for the continuity recorder."""
    query = {"since_seq": 0, "limit": 1000}
    for pair in rest:
        key, sep, value = pair.partition("=")
        if not sep or key not in _CONTINUITY_KEYS:
            return _fail(as_json, "usage", f"usage: opendj {CONTINUITY_USAGE}", EXIT_FAILED)
        try:
            query[_CONTINUITY_KEYS[key]] = int(value)
        except ValueError:
            return _fail(as_json, "usage", f"{key} needs an integer, got {value!r}", EXIT_FAILED)
    path = f"{CONTINUITY_PATH}?since_seq={query['since_seq']}&limit={query['limit']}"
    return _call("GET", path, None, as_json=as_json, lock=lock)


def run_clock(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    if rest:
        return _fail(as_json, "usage", f"link_clock takes no arguments, got {rest[0]!r}", EXIT_FAILED)
    return _call("GET", CLOCK_PATH, None, as_json=as_json, lock=lock)


def run_peer(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj b2b_peer [--overview]``: LINK-26 parity for the PEER row (the other laptop's decks)."""
    extra = [arg for arg in rest if arg != "--overview"]
    if extra:
        return _fail(as_json, "usage", f"b2b_peer takes only --overview, got {extra[0]!r}", EXIT_FAILED)
    with_overview = 1 if "--overview" in rest else 0
    return _call("GET", f"{PEER_PATH}?with_overview={with_overview}", None, as_json=as_json, lock=lock)


SHOUT_USAGE = (
    "b2b_shout list | presets | send <preset_id> [--stable-id <id>] | say <text> (TEMPORARY free text) | "
    "reply <shout_id> up|wait|down|dismiss | ack <shout_id>"
)


def run_shout(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj b2b_shout ...``: LINK-29..31 parity for the shout button and its bubbles."""
    args = list(rest)
    verb = args.pop(0) if args else ""
    if verb in ("list", "presets") and not args:
        return _call("GET", "/api/v1/b2b/shouts", None, as_json=as_json, lock=lock)
    if verb == "send" and len(args) in (1, 3) and (len(args) == 1 or args[1] == "--stable-id"):
        body: dict[str, Any] = {"preset_id": args[0]}
        if len(args) == 3:
            body["stable_id"] = args[2]
        return _call("POST", "/api/v1/b2b/shout", body, as_json=as_json, lock=lock)
    if verb == "say" and args:
        return _call(
            "POST", "/api/v1/b2b/shout", {"preset_id": "free_text", "text": " ".join(args)}, as_json=as_json, lock=lock
        )
    if verb == "reply" and len(args) == 2:
        return _call("POST", f"/api/v1/b2b/shout/{args[0]}/reply", {"reply": args[1]}, as_json=as_json, lock=lock)
    if verb == "ack" and len(args) == 1:
        return _call("POST", f"/api/v1/b2b/shout/{args[0]}/ack", None, as_json=as_json, lock=lock)
    return _fail(as_json, "usage", f"usage: opendj {SHOUT_USAGE}", EXIT_FAILED)


#: `hidden`, not --hidden: the top-level parser rejects dashed options after the verb.
CURSOR_USAGE = "b2b_cursor peer | own | send <anchor> <fx> <fy> <vx> <vy> [hidden]"


def run_cursor(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj b2b_cursor ...``: B2BCURSOR-01..03 parity for the peer cursor overlay."""
    args = list(rest)
    verb = args.pop(0) if args else ""
    if verb == "peer" and not args:
        return _call("GET", "/api/v1/b2b/cursor/peer", None, as_json=as_json, lock=lock)
    if verb == "own" and not args:
        return _call("GET", "/api/v1/b2b/cursor/latest", None, as_json=as_json, lock=lock)
    if verb == "send" and len(args) in (5, 6) and (len(args) == 5 or args[5] == "hidden"):
        try:
            fx, fy, vx, vy = (float(value) for value in args[1:5])
        except ValueError:
            return _fail(
                as_json, "usage", f"fx, fy, vx and vy must be numbers; usage: opendj {CURSOR_USAGE}", EXIT_FAILED
            )
        body = {"anchor": args[0], "fx": fx, "fy": fy, "vx": vx, "vy": vy, "visible": len(args) == 5}
        return _call("POST", "/api/v1/b2b/cursor", body, as_json=as_json, lock=lock)
    return _fail(as_json, "usage", f"usage: opendj {CURSOR_USAGE}", EXIT_FAILED)


def _print_cursor(payload: dict[str, Any]) -> None:
    if "cursor" not in payload:  # the POST acknowledgement: {seq, epoch}
        print(f"sent: cursor seq {payload.get('seq')} (epoch {payload.get('epoch')})")
        return
    peer = payload.get("peer")
    if isinstance(peer, dict):
        print(
            f"peer: {payload.get('machine')} at {peer.get('url')} (reachable {peer.get('reachable')}"
            f"{', ' + str(peer.get('code')) if peer.get('code') else ''}, rtt {payload.get('rtt_ms')} ms)"
        )
    else:
        print(f"me: {payload.get('machine')} (seq {payload.get('seq')})")
    cursor = payload.get("cursor")
    if not isinstance(cursor, dict):
        print("  cursor: none sent yet")
        return
    print(
        f"  cursor: {cursor.get('anchor')} at fx {cursor.get('fx')}, fy {cursor.get('fy')} | "
        f"visible {cursor.get('visible')} | age {cursor.get('age_ms')} ms | seq {cursor.get('seq')}"
    )


def _internet_invite_line(invite: dict[str, Any]) -> str:
    return (
        f"invite: {invite.get('code')} ({invite.get('state')}, {invite.get('attempts_left')} tries left, "
        f"expires in {invite.get('expires_in_s')} s at {invite.get('expires_at')})"
    )


def _print_internet(payload: dict[str, Any]) -> None:
    """B2BNET-12: the internet pairing's named state, as the panel shows it."""
    if "state" not in payload or "paired" not in payload:  # POST /b2b/internet/invite answers the invite alone
        print(_internet_invite_line(payload))
        return
    reason = payload.get("state_reason")
    print(f"state: {payload.get('state')}" + (f" ({reason})" if reason else ""))
    print(f"relay: {payload.get('relay_url') or '--'}")
    if payload.get("paired"):
        channel = payload.get("channel") or {}
        print(f"paired: {payload.get('peer_label') or '--'} ({payload.get('role')}, since {payload.get('paired_at')})")
        print(
            f"  channel: connected {channel.get('connected')}, relay socket {channel.get('relay_connected')}, "
            f"session since {channel.get('connected_since') or '--'}"
        )
    if payload.get("invite"):
        print(_internet_invite_line(payload["invite"]))


def _print_pairing(payload: dict[str, Any]) -> None:
    """B2BPAIR-04 and B2BREADDR-05: the pairing card's lines, the partner's address state included."""
    if "paired" not in payload:  # POST /b2b/invite answers the invite alone
        print(f"invite: {payload.get('code')} (open {payload.get('open')}, {payload.get('attempts_left')} tries left)")
        return
    if payload.get("paired"):
        print(
            f"paired: {payload.get('peer_label')} ({payload.get('role')}, since {payload.get('paired_at')}) "
            f"at {payload.get('peer_url')} | path {payload.get('path') or payload.get('selected_path') or '--'}"
        )
        state = payload.get("peer_state")
        if state == "searching":
            print(
                f"  peer_state: searching for {payload.get('peer_search_s')} s, {payload.get('peer_search_attempts')} "
                f"rounds, {payload.get('peer_refused')} refused | last address {payload.get('peer_address')}"
            )
        elif state == "readdressed":
            print(
                f"  peer_state: readdressed {payload.get('peer_previous_address')} -> {payload.get('peer_address')} "
                f"at {payload.get('peer_state_since')} (recovery {payload.get('peer_recovery_s')} s)"
            )
        else:
            print(f"  peer_state: {state or '--'} | address {payload.get('peer_address') or '--'}")
        if payload.get("peer_state_detail"):
            print(f"  {payload['peer_state_detail']}")
    else:
        print("paired: no")
    door, invite = payload.get("door") or {}, payload.get("invite")
    print(
        f"door: {'running on port ' + str(door.get('port')) if door.get('running') else 'closed'}"
        f"{' | error ' + str(door.get('error')) if door.get('error') else ''} | device_id {payload.get('device_id')}"
    )
    if isinstance(invite, dict):
        print(f"invite: {invite.get('code')} (open {invite.get('open')}, {invite.get('attempts_left')} tries left)")


PAIRING_PATH = "/api/v1/b2b/pairing"
PAIR_USAGE = "b2b_pair status | invite | cancel | accept <code> | forget"
#: One row per pairing action; the MCP tools (mcp_b2b_tools.py) map onto the same routes.
PAIR_ROUTES: dict[str, tuple[str, str]] = {
    "status": ("GET", PAIRING_PATH),
    "invite": ("POST", "/api/v1/b2b/invite"),
    "cancel": ("DELETE", "/api/v1/b2b/invite"),
    "accept": ("POST", "/api/v1/b2b/accept"),
    "forget": ("DELETE", PAIRING_PATH),
}
#: Per pairing action, how long the CLI waits for the engine (explicit, never a global bump).
PAIR_TIMEOUTS_S: dict[str, float] = {
    "status": REQUEST_TIMEOUT_S,
    "invite": PAIRING_NETWORK_TIMEOUT_S,
    "cancel": REQUEST_TIMEOUT_S,
    "accept": PAIRING_NETWORK_TIMEOUT_S,
    "forget": REQUEST_TIMEOUT_S,
}


def run_pair(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj b2b_pair ...``: B2BPAIR-01..03 parity for the Invite / Accept / Forget card."""
    args = list(rest)
    action = args.pop(0) if args else ""
    if action not in PAIR_ROUTES or len(args) != (1 if action == "accept" else 0):
        return _fail(as_json, "usage", f"usage: opendj {PAIR_USAGE}", EXIT_FAILED)
    method, path = PAIR_ROUTES[action]
    body = {"code": args[0]} if action == "accept" else None
    return _call(method, path, body, as_json=as_json, lock=lock, timeout_s=PAIR_TIMEOUTS_S[action])


INTERNET_PATH = "/api/v1/b2b/internet"
INTERNET_USAGE = "b2b_internet status | invite | cancel | accept <code> | door GET|POST <path> [json body] | forget"
#: One row per internet pairing action (B2BNET-05); the door verb is handled separately.
INTERNET_ROUTES: dict[str, tuple[str, str]] = {
    "status": ("GET", "/api/v1/b2b/internet"),
    "invite": ("POST", "/api/v1/b2b/internet/invite"),
    "cancel": ("DELETE", "/api/v1/b2b/internet/invite"),
    "accept": ("POST", "/api/v1/b2b/internet/accept"),
    "forget": ("DELETE", "/api/v1/b2b/internet/pairing"),
}
#: The relay round trips (nameplate, SPAKE2 legs, first Noise session) are network-bound.
INTERNET_NETWORK_TIMEOUT_S = 40.0


def run_internet(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj b2b_internet ...``: B2BNET-05 parity for pairing and door messages over the relay."""
    args = list(rest)
    action = args.pop(0) if args else ""
    if action == "door" and len(args) in (2, 3) and args[0].upper() in ("GET", "POST"):
        try:
            body = json.loads(args[2]) if len(args) == 3 else None
        except ValueError as exc:
            return _fail(as_json, "usage", f"the door body must be JSON: {exc}", EXIT_FAILED)
        path, _, query = args[1].partition("?")
        payload = {"method": args[0].upper(), "path": path, "query": query, "body": body}
        return _call(
            "POST",
            "/api/v1/b2b/internet/door",
            payload,
            as_json=as_json,
            lock=lock,
            timeout_s=INTERNET_NETWORK_TIMEOUT_S,
        )
    if action not in INTERNET_ROUTES or len(args) != (1 if action == "accept" else 0):
        return _fail(as_json, "usage", f"usage: opendj {INTERNET_USAGE}", EXIT_FAILED)
    method, route = INTERNET_ROUTES[action]
    request_body = {"code": args[0]} if action == "accept" else None
    timeout = INTERNET_NETWORK_TIMEOUT_S if action in ("invite", "accept") else REQUEST_TIMEOUT_S
    return _call(method, route, request_body, as_json=as_json, lock=lock, timeout_s=timeout)


DEMO_USAGE = "b2b_demo status | start [speed=<0.25..20>] [start-at=<script seconds>] [leave-active] | stop"
#: key=value, not --flags: the top-level parser rejects dashed options after the verb.
_DEMO_KEYS = {"speed": "speed", "start-at": "start_at_s"}


def run_demo(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj b2b_demo ...``: B2BDEMO-04 parity for "Try a demo" / "Exit demo"."""
    args = list(rest)
    action = args.pop(0) if args else ""
    if action == "status" and not args:
        return _call("GET", "/api/v1/b2b/demo", None, as_json=as_json, lock=lock)
    if action == "stop" and not args:
        return _call("POST", "/api/v1/b2b/demo", {"action": "stop"}, as_json=as_json, lock=lock)
    if action == "start":
        body: dict[str, Any] = {"action": "start"}
        for pair in args:
            if pair == "leave-active":  # B2BDEMO-06: "Leave and start demo"
                body["leave_active"] = True
                continue
            key, sep, value = pair.partition("=")
            if not sep or key not in _DEMO_KEYS:
                return _fail(as_json, "usage", f"usage: opendj {DEMO_USAGE}", EXIT_FAILED)
            try:
                body[_DEMO_KEYS[key]] = float(value)
            except ValueError:
                return _fail(as_json, "usage", f"{key} needs a number, got {value!r}", EXIT_FAILED)
        return _call("POST", "/api/v1/b2b/demo", body, as_json=as_json, lock=lock)
    return _fail(as_json, "usage", f"usage: opendj {DEMO_USAGE}", EXIT_FAILED)


ROOM_USAGE = "b2b_room | b2b_room speakers on|off|unset"


def _on_off(value: Any) -> str:
    return "on" if value is True else "off" if value is False else str(value)


def _print_room(payload: dict[str, Any]) -> None:
    if "room" not in payload:  # the speakers answer: this laptop only
        print(
            f"speakers: {_on_off(payload.get('speakers_on'))} ({payload.get('source')}), "
            f"applied by the page: {payload.get('applied')}"
        )
        return
    local, peer = payload.get("local") or {}, payload.get("peer") or {}
    print(f"room: {payload.get('room')}")
    print(f"  this laptop: speakers {_on_off(local.get('speakers_on'))}, applied by the page: {local.get('applied')}")
    print(f"  their laptop: speakers {_on_off(peer.get('speakers_on'))} ({peer.get('reason') or 'reported'})")
    warning = payload.get("warning")
    if warning:
        print(f"[WARN] {warning.get('code')}: {warning.get('text')}")


def _num(value: Any, unit: str = "") -> str:
    """A reported number as printed by the CLI (never in exponent form: a clock offset between two
    laptops is millions of ms); ``--`` when the engine did not report it."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "--"
    text = str(value) if isinstance(value, int) else f"{value:.2f}".rstrip("0").rstrip(".")
    return f"{text}{unit}"


def _flag(value: Any) -> str:
    return "--" if not isinstance(value, bool) else "on" if value else "off"


def _count_pair(first: Any, second: Any) -> str:
    return f"{_num(first)} / {_num(second)}"


def _print_partner_audio(payload: dict[str, Any]) -> None:
    """B2BAUDIO-06, -11: the same intent and applied status the PARTNER AUDIO panel shows."""
    intent = payload.get("intent") or {}
    print(
        f"intent: send {_flag(intent.get('send'))}, receive {_flag(intent.get('receive'))}, "
        f"gain {_num(intent.get('gain'))} (revision {_num(intent.get('revision'))})"
    )
    paired = payload.get("peer_configured")
    print(f"partner: {'paired' if paired is True else 'not paired' if paired is False else '--'}")
    applied = payload.get("applied")
    if not isinstance(applied, dict):
        print(f"applied: {payload.get('applied_note') or 'unknown (the engine gave no reason)'}")
        return
    hidden = ", page hidden" if payload.get("page_hidden") is True else ""
    print(
        f"applied status: {_num(payload.get('stale_ms'), ' ms')} old, source {payload.get('applied_source') or '--'}{hidden}"
    )
    send, receive = applied.get("send") or {}, applied.get("receive") or {}
    print(
        f"  send: {send.get('state') or '--'}, connected {_flag(send.get('connected'))}, "
        f"reconnects {_num(send.get('reconnects'))}, {_num(send.get('bitrate_kbps'), ' kbps')}, "
        f"codec {send.get('codec') or '--'}, relay {send.get('relay') or '--'}, "
        f"skipped {_num(send.get('skipped_packets'))}, uncopied {_num(send.get('uncopied_packets'))}"
    )
    # B2BAUDIO-15, -19: why the stream is on its codec, and the cadence of this laptop's audio thread.
    print(
        f"    codec reason: {send.get('codec_reason') or '--'}, codec changes {_num(send.get('codec_changes'))}, "
        f"clean {_num(send.get('codec_clean_s'), ' s')} of {_num(send.get('codec_retry_after_s'), ' s')}, "
        f"test load {_flag(send.get('codec_canary'))}, feed gap {_num(send.get('feed_gap_ms'), ' ms')}, "
        f"queued peak {_num(send.get('buffered_peak_bytes'), ' bytes')}"
    )
    print(
        f"  receive: {receive.get('state') or '--'}, connected {_flag(receive.get('connected'))}, "
        f"reconnects {_num(receive.get('reconnects'))}, graph reattaches {_num(receive.get('graph_reattaches'))}, "
        f"resyncs {_num(receive.get('resyncs'))}, codec {receive.get('codec') or '--'}, relay {receive.get('relay') or '--'}"
    )
    print(
        f"    latency {_num(receive.get('latency_ms'), ' ms')}, room delay {_num(receive.get('applied_delay_ms'), ' ms')}, "
        f"jitter buffer {_num(receive.get('jitter_buffer_ms'), ' ms')} "
        f"(target {_num(receive.get('jitter_target_ms'), ' ms')}), gain {_num(receive.get('gain'))}"
    )
    # B2BAUDIO-13: the delay the network asks for, the slowest packet of the last second, what the target is doing.
    print(
        f"    target delay: wanted {_num(receive.get('jitter_wanted_ms'), ' ms')}, "
        f"slowest arrival {_num(receive.get('arrival_delay_ms'), ' ms')}, state {receive.get('target_state') or '--'}, "
        f"network gap {_num(receive.get('network_gap_ms'), ' ms')}, codec reason: {receive.get('codec_reason') or '--'}"
    )
    lost_received = _count_pair(receive.get("packets_lost"), receive.get("packets_received"))
    print(
        f"    loss {_num(receive.get('packet_loss_pct'), '%')} (lost / received {lost_received}), "
        f"concealment events {_num(receive.get('concealment_events'))}, "
        f"late {_num(receive.get('packets_late'))}, dropped unplayed {_num(receive.get('packets_discarded'))}, "
        f"never arrived {_num(receive.get('packets_lost_network'))}"
    )
    # B2BAUDIO-22, -20: how much of the output was real audio, and each laptop's audio output latency.
    print(
        f"    played {_num(receive.get('played_pct'), '%')} of the last 5 s, "
        f"audio output latency: here {_num(receive.get('output_latency_ms'), ' ms')}, "
        f"partner {_num(receive.get('partner_output_latency_ms'), ' ms')}"
    )
    print(
        f"    level peak {_num(receive.get('level_peak_dbfs'), ' dBFS')}, rms {_num(receive.get('level_rms_dbfs'), ' dBFS')}"
    )
    # B2BAUDIO-17: after the fader, Speakers switch, master volume and mute (-120 dBFS: silence).
    print(
        f"    room level peak {_num(receive.get('room_level_peak_dbfs'), ' dBFS')}, "
        f"rms {_num(receive.get('room_level_rms_dbfs'), ' dBFS')}, "
        f"room alignment {_num(receive.get('room_alignment_ms'), ' ms')}"
    )
    print(
        f"    clock rtt {_num(receive.get('clock_rtt_ms'), ' ms')}, offset {_num(receive.get('clock_offset_ms'), ' ms')}, "
        f"jitter {_num(receive.get('clock_offset_jitter_ms'), ' ms')}, "
        f"bound {_num(receive.get('clock_offset_bound_ms'), ' ms')}"
    )
    # B2BAUDIO-18: the signalling poll (the partner's door), apart from the stream.
    signal = applied.get("signal")
    if not isinstance(signal, dict):
        print("  signalling: --")
    elif signal.get("ok") is False:
        print(
            f"[WARN] signalling: failing, {_num(signal.get('failures'))} polls over {_num(signal.get('failing_for_ms'), ' ms')} "
            f"({_num(signal.get('failures_total'))} failed since page load): {signal.get('last_error') or '--'}"
        )
    else:
        print(
            f"  signalling: {'ok' if signal.get('ok') is True else '--'}, door {_num(signal.get('door_rtt_ms'), ' ms')}, "
            f"{_num(signal.get('failures_total'))} polls failed since page load"
        )
    for side, status in (("send", send), ("receive", receive)):
        for key, label in (("waiting_on", "waiting on"), ("notice", "notice"), ("error", "error")):
            if status.get(key):
                print(f"[WARN] {side} {label}: {status[key]}")


def run_room(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj b2b_room [speakers on|off|unset]``: B2BROOM-01..03, -05 parity for the Speakers switch and Room line."""
    if not rest:
        return _call("GET", ROOM_PATH, None, as_json=as_json, lock=lock)
    if len(rest) == 2 and rest[0] == "speakers" and rest[1] in ("on", "off"):
        return _call("PUT", SPEAKERS_PATH, {"speakers_on": rest[1] == "on"}, as_json=as_json, lock=lock)
    if len(rest) == 2 and rest[0] == "speakers" and rest[1] == "unset":
        # B2BROOM-05: forget the stored choice (source goes back to unset, speakers on).
        return _call("DELETE", SPEAKERS_PATH, None, as_json=as_json, lock=lock)
    return _fail(as_json, "usage", f"usage: opendj {ROOM_USAGE}", EXIT_FAILED)


PARTNER_AUDIO_USAGE = "b2b_partner_audio | b2b_partner_audio send on|off | receive on|off | gain <0..2>"


def run_partner_audio(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj b2b_partner_audio [send on|off | receive on|off | gain X]``: B2BAUDIO-06 parity for
    the LINK panel's PARTNER AUDIO control (``GET``/``PUT /api/v1/b2b/partner-audio``)."""
    if not rest:
        return _call("GET", PARTNER_AUDIO_PATH, None, as_json=as_json, lock=lock)
    if len(rest) == 2 and rest[0] in ("send", "receive") and rest[1] in ("on", "off"):
        return _call("PUT", PARTNER_AUDIO_PATH, {rest[0]: rest[1] == "on"}, as_json=as_json, lock=lock)
    if len(rest) == 2 and rest[0] == "gain":
        try:
            gain = float(rest[1])
        except ValueError:
            return _fail(as_json, "usage", f"gain needs a number, got {rest[1]!r}", EXIT_FAILED)
        return _call("PUT", PARTNER_AUDIO_PATH, {"gain": gain}, as_json=as_json, lock=lock)
    return _fail(as_json, "usage", f"usage: opendj {PARTNER_AUDIO_USAGE}", EXIT_FAILED)


def run_verb(head: str, rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """One entry for the HTTP-parity link verbs (``opendj <head>``)."""
    runners = {
        "link_clock": run_clock,
        "b2b_peer": run_peer,
        "link_transports": run_transports,
        "b2b_shout": run_shout,
        "b2b_cursor": run_cursor,
        "b2b_pair": run_pair,
        "b2b_internet": run_internet,
        "b2b_demo": run_demo,
        "link_continuity": run_continuity,
        "b2b_multicast": run_multicast,
        "link_relay": run_relay,
        "b2b_room": run_room,
        "b2b_partner_audio": run_partner_audio,
    }
    return runners[head](rest, as_json=as_json, lock=lock)
