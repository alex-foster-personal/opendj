"""LINK-10 / LINK-11: Ableton Link tempo sync over a Carabiner sidecar.

``GET /api/v1/link`` reports the session; ``POST /api/v1/link`` joins or leaves
it; ``POST /api/v1/link/tempo`` proposes a session tempo. The page decides who
follows whom (``link-tempo.svelte.ts``); this route only carries tempo and peer
count between the page and Carabiner.

B2B phase (LINK-12..LINK-16, private-path-redacted): ``GET /link/clock``
reports the session timeline against Link host time, ``POST /link/clock/ping``
answers Link host time for the page's clock-offset estimate, ``POST /link/beat``
requests or forces a beat at a Link time, ``GET /link/transports`` lists the
possible Link paths and which one reaches the peer (LINK-32), ``POST /link/role`` asks to be ON AIR
(Link follows it) or FOLLOWING (it follows Link). LINKROLE-01: the engine owns the role
(``apps/b2b_sync/link_roles.py``): an ON AIR request is a numbered take-over, a later take-over by
the peer makes this engine follow with the reason, and ``POST /link/tempo`` is refused while the
live peer holds the turn. The page renders the role and acts on it. Every route answers 403 with
the reason while the ``link.tempo_sync`` flag is off, which it is by default.

LINK-122..124: when a join finds nothing answering, the engine provides Carabiner itself
(``apps/ableton_link/carabiner_supervisor.py``: reuse an external one, else on macOS install the
pinned release on first use and run it as this engine's child). A failure is a 503 whose detail
starts with ``[carabiner_<code>]``; ``GET /api/v1/link`` names the source in ``carabiner_source``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from apps.ableton_link import CarabinerClient, CarabinerUnavailable
from apps.ableton_link.carabiner import MAX_LINK_BPM, MIN_LINK_BPM, carabiner_port
from apps.ableton_link.carabiner_provider import CarabinerProvisionError, install_pinned_carabiner
from apps.ableton_link.carabiner_supervisor import CarabinerSupervisor
from apps.ableton_link.link_clock import DEFAULT_QUANTUM, beat_at_time, link_now_us, phase_of
from apps.ableton_link.link_reach import LinkReachListener
from apps.ableton_link.link_transports import (
    CarabinerView,
    RttWindow,
    build_transports,
    interface_subnets,
    link_reach,
    linux_hardware_ports,
    local_ipv4_addresses,
    parse_hardware_ports,
    up_interfaces,
)
from apps.b2b_sync.http import LaneLead, LinkRelay, LinkRole, RoleAuthority
from apps.shared import events

#: LINK-118: Carabiner reported a Link session tempo or timeline move; the page re-reads
#: GET /link/clock. Mirrors TOPIC_LINK_CHANGED in the frontend's api/events-bus.ts.
LINK_CHANGED_TOPIC: str = "link.changed"

router = APIRouter(prefix="/link", tags=["link"])
MOUNT_UNDER_API_PREFIX = True

LINK_FLAG_ID = "link.tempo_sync"
LINK_DISABLED = (
    "Ableton Link tempo sync is off in this build (feature flag link.tempo_sync is off; see GET /api/v1/flags)"
)
_STATE_KEY = "link_tempo_client"
#: LINKROLE-01: this engine's ``RoleAuthority`` (``role_authority``); the demo swaps it whole.
_ROLE_KEY = "link_b2b_role"
#: B2BRELAY-07: routes/link_relay.py owns the relay (it imports this module, so it is read by key here).
_RELAY_KEY = "b2b_link_relay"
#: B2BDEMO-02: while a demo runs, JOIN dials the demo's virtual Link (routes/b2b_demo.py), never Carabiner.
LINK_PORT_OVERRIDE_KEY = "link_carabiner_port_override"
#: LINK-122: the engine's Carabiner supervisor (``carabiner_supervisor``); a test installs its own.
SUPERVISOR_KEY = "link_carabiner_supervisor"
_STATE_LOCK = threading.Lock()
_SUPERVISOR_LOCK = threading.Lock()
_ROLE_INIT_LOCK = threading.Lock()


class LinkStatusOut(BaseModel):
    enabled: bool
    connected: bool
    #: Other Link peers in the session (Carabiner itself not counted).
    peers: int | None
    bpm: float | None
    beat: float | None
    carabiner: str
    error: str | None
    #: LINK-123: who provides Carabiner: ``idle`` (not needed yet), ``external`` (already running:
    #: launchd agent, ``just link-up``), ``installing``, ``starting``, ``supervised`` (this engine's
    #: child, see ``carabiner_pid``), ``respawning``, ``failed:<code>``, ``unmanaged`` (not macOS).
    carabiner_source: str = "idle"
    carabiner_pid: int | None = None
    #: LINK-123: the plain-words reason behind ``carabiner_source``.
    carabiner_detail: str | None = None


class LinkClockOut(BaseModel):
    enabled: bool
    connected: bool
    peers: int | None
    bpm: float | None
    quantum: float
    #: Link host time (mach_absolute_time in us) when this answer was built.
    link_now_us: int
    #: Link host time of session beat 0 (Carabiner ``:start``); beat(t) is a line from here.
    start_us: float | None
    beat: float | None
    phase: float | None
    playing: bool | None
    role: LinkRole
    #: LINKROLE-01: this engine's take-over number while ON AIR, else null.
    took_seq: int | None = None
    #: LINKROLE-01: why the role last changed when the engine changed it (a later take-over by the
    #: peer, a timeline jump), else null. The page shows it.
    role_reason: str | None = None
    #: LINKROLE-01: this engine's id, the key both laptops compare on a tie (take-over, lane grid).
    engine_id: str | None = None
    #: LINKLANE-01: whose grid the shared lane draws (``self`` or ``peer``), and why. The page draws it.
    lane_lead: LaneLead | None = None
    lane_lead_reason: str | None = None
    carabiner: str
    error: str | None
    #: B2BRELAY-07: 1 while the Link relay carries the session to a partner Link cannot see (multicast
    #: blocked), else 0. ``peers`` stays Link's own count; the session's partners are the sum.
    relay_peers: int = 0


class LinkPingOut(BaseModel):
    link_now_us: int


class LinkBeatIn(BaseModel):
    beat: float
    at_link_us: int = Field(gt=0)
    force: bool
    quantum: float = Field(default=DEFAULT_QUANTUM, gt=0)


class LinkRoleIn(BaseModel):
    role: LinkRole
    #: Why this side follows (the page's timeline-jump demotion); ignored for ON AIR.
    reason: str | None = Field(default=None, max_length=300)
    #: LINKROLE-03: ``timeline_jump`` asks the engine to decide (it keeps ON AIR while the live
    #: partner claims FOLLOWING); absent, FOLLOWING is the DJ's or an agent's choice and always applies.
    cause: Literal["timeline_jump"] | None = None


class LinkEnableIn(BaseModel):
    enabled: bool


class LinkTempoIn(BaseModel):
    bpm: float = Field(ge=MIN_LINK_BPM, le=MAX_LINK_BPM)


def _refuse_when_off(request: Request) -> None:
    store = getattr(request.app.state, "feature_flags", None)
    # No store (a bare test app) resolves the flag to its declared default: off.
    if store is None or not store.enabled(LINK_FLAG_ID):
        raise HTTPException(status_code=403, detail=LINK_DISABLED)


def _client(request: Request) -> CarabinerClient | None:
    client = getattr(request.app.state, _STATE_KEY, None)
    return client if isinstance(client, CarabinerClient) else None


def _join_port(request: Request) -> int:
    """The port JOIN dials: a running demo's virtual Link, else Carabiner's."""
    override = getattr(request.app.state, LINK_PORT_OVERRIDE_KEY, None)
    return override if isinstance(override, int) else _port_or_503()


def _port_or_503() -> int:
    try:
        return carabiner_port()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _source_fields(app: Any) -> dict[str, Any]:
    supervisor = getattr(app.state, SUPERVISOR_KEY, None)
    if not isinstance(supervisor, CarabinerSupervisor):
        return {"carabiner_source": "idle", "carabiner_pid": None, "carabiner_detail": None}
    status = supervisor.status()
    return {"carabiner_source": status.label, "carabiner_pid": status.pid, "carabiner_detail": status.detail}


def _status(client: CarabinerClient | None, app: Any) -> dict[str, Any]:
    if client is None:
        return {
            "enabled": False,
            "connected": False,
            "peers": None,
            "bpm": None,
            "beat": None,
            "carabiner": f"127.0.0.1:{_port_or_503()}",
            "error": None,
            **_source_fields(app),
        }
    snap = client.snapshot()
    return {
        "enabled": True,
        "connected": snap.connected,
        "peers": snap.peers,
        "bpm": snap.bpm,
        "beat": snap.beat,
        "carabiner": client.address,
        "error": snap.error,
        **_source_fields(app),
    }


def carabiner_supervisor(app: Any, port: int) -> CarabinerSupervisor:
    """LINK-122: this engine's one Carabiner supervisor for ``port``, made on first need. A port
    change (``MDT_CARABINER_PORT`` moved) stops the old one first; a foreign value is a bug."""
    with _SUPERVISOR_LOCK:
        current = getattr(app.state, SUPERVISOR_KEY, None)
        if current is not None and not isinstance(current, CarabinerSupervisor):
            raise TypeError(f"app.state.{SUPERVISOR_KEY} holds {type(current).__name__}, not a CarabinerSupervisor")
        if current is not None and current.port != port:
            current.stop()
            current = None
        if current is None:
            current = CarabinerSupervisor(port, install=install_pinned_carabiner)
            setattr(app.state, SUPERVISOR_KEY, current)
        return current


def shutdown(app: Any) -> None:
    """Engine lifespan end: leave Link and terminate the Carabiner child this engine started."""
    client = getattr(app.state, _STATE_KEY, None)
    if isinstance(client, CarabinerClient):
        client.stop()
    supervisor = getattr(app.state, SUPERVISOR_KEY, None)
    if isinstance(supervisor, CarabinerSupervisor):
        supervisor.stop()


def _dial_providing_carabiner(request: Request, port: int) -> CarabinerClient:
    """Dial Carabiner; when nothing answers, have the supervisor provide one, then dial again.
    A running demo's virtual Link is dialed as-is (it is never Carabiner)."""
    client = new_link_client(port)
    demo = isinstance(getattr(request.app.state, LINK_PORT_OVERRIDE_KEY, None), int)
    try:
        client.start()
    except CarabinerUnavailable as first:
        if demo:
            raise HTTPException(status_code=503, detail=str(first)) from first
        supervisor = carabiner_supervisor(request.app, port)
        try:
            decision = supervisor.provision()
        except CarabinerProvisionError as exc:
            raise HTTPException(status_code=503, detail=f"{exc.user_message} ({first})") from exc
        if decision == "refuse_platform":
            raise HTTPException(status_code=503, detail=f"{first} {supervisor.status().detail}") from first
        client = new_link_client(port)
        try:
            client.start()
        except CarabinerUnavailable as again:
            raise HTTPException(status_code=503, detail=str(again)) from again
        return client
    if not demo:
        carabiner_supervisor(request.app, port).note_dialed()
    return client


def _publish_link_changed() -> None:
    events.publish(LINK_CHANGED_TOPIC, {})


def new_link_client(port: int) -> CarabinerClient:
    """The ONE way a route dials Carabiner: a client that publishes ``link.changed`` on every
    session tempo or timeline move, so no join path falls back to the page's 4 Hz poll."""
    return CarabinerClient(port=port, on_session_change=_publish_link_changed)


@router.get("", response_model=LinkStatusOut)
def api_link_status(request: Request) -> dict[str, Any]:
    _refuse_when_off(request)
    return _status(_client(request), request.app)


@router.post("", response_model=LinkStatusOut)
def api_link_enable(request: Request, body: LinkEnableIn) -> dict[str, Any]:
    """Join (dial Carabiner) or leave the Link session. A first join with no Carabiner
    listening is 503 with the reason, and nothing is left half-joined. While an already joined
    client re-dials a restarting Carabiner (LINK-121) a join is 503 and stays joined."""
    _refuse_when_off(request)
    with _STATE_LOCK:
        current = _client(request)
        if not body.enabled:
            if current is not None:
                current.stop()
            setattr(request.app.state, _STATE_KEY, None)
            return _status(None, request.app)
        if current is not None and current.snapshot().error is None:
            return _status(current, request.app)
        if current is not None and current.snapshot().rejoining:
            # LINK-121: Carabiner is restarting and this client is re-dialing it. A press now is
            # 503 with the reason, but the joined intent stays: the rejoin restores Link itself.
            raise HTTPException(status_code=503, detail=current.snapshot().error)
        if current is not None:
            current.stop()
        setattr(request.app.state, _STATE_KEY, None)
        client = _dial_providing_carabiner(request, _join_port(request))
        setattr(request.app.state, _STATE_KEY, client)
        return _status(client, request.app)


@router.post("/tempo", response_model=LinkStatusOut)
def api_link_tempo(request: Request, body: LinkTempoIn) -> dict[str, Any]:
    """Propose a session tempo to every Link peer (this machine leads). LINKROLE-01: refused with
    409 ``not_your_turn`` while this engine follows a live peer that is ON AIR (Link is
    last-writer-wins, so only the side whose turn it is may write the session tempo)."""
    _refuse_when_off(request)
    client = _client(request)
    if client is None:
        raise HTTPException(status_code=409, detail='Link is not joined: POST /api/v1/link {"enabled": true} first')
    if role_authority(request.app).peer_holds_turn(now_s=time.monotonic()):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "not_your_turn",
                "message": (
                    "The other laptop is ON AIR, so only it sets the session tempo. "
                    'Take over first (POST /api/v1/link/role {"role": "on_air"}).'
                ),
            },
        )
    try:
        client.set_bpm(body.bpm)
    except CarabinerUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return _status(client, request.app)


# ------------------------------------------------------------ B2B phase


def role_authority(app: Any) -> RoleAuthority:
    """LINKROLE-01: this engine's one role authority, made on first use with a fresh engine id
    (the take-over tie-break key). A foreign value under the key is a bug, never replaced."""
    with _ROLE_INIT_LOCK:
        current = getattr(app.state, _ROLE_KEY, None)
        if current is None:
            current = RoleAuthority(uuid.uuid4().hex)
            setattr(app.state, _ROLE_KEY, current)
        if not isinstance(current, RoleAuthority):
            raise TypeError(f"app.state.{_ROLE_KEY} holds {type(current).__name__}, not a RoleAuthority")
        return current


def _relay_peers(request: Request) -> int:
    relay = getattr(request.app.state, _RELAY_KEY, None)
    return relay.relay_peers() if isinstance(relay, LinkRelay) else 0


def _role_fields(request: Request) -> dict[str, Any]:
    authority = role_authority(request.app)
    snap = authority.snapshot()
    lead, lead_reason = authority.lane_lead(now_s=time.monotonic())
    return {
        "role": snap["role"],
        "took_seq": snap["took_seq"],
        "role_reason": snap["reason"],
        "engine_id": snap["engine_id"],
        "lane_lead": lead,
        "lane_lead_reason": lead_reason,
    }


def _clock(request: Request, client: CarabinerClient | None, *, strict: bool = True) -> dict[str, Any]:
    """The clock answer. ``strict``: a joined-but-silent Carabiner is a 503;
    otherwise it is ``connected: false`` with the reason in ``error``."""
    now_us = link_now_us()
    base: dict[str, Any] = {
        "enabled": client is not None,
        "connected": False,
        "peers": None,
        "bpm": None,
        "quantum": DEFAULT_QUANTUM,
        "link_now_us": now_us,
        "start_us": None,
        "beat": None,
        "phase": None,
        "playing": None,
        **_role_fields(request),
        "carabiner": client.address if client is not None else f"127.0.0.1:{_port_or_503()}",
        "error": None,
        "relay_peers": _relay_peers(request),
    }
    if client is None:
        return base
    snap = client.snapshot()
    if not snap.connected and not strict:
        base["error"] = snap.error or f"Carabiner on {client.address} has not reported the session yet"
        return base
    if not snap.connected:
        raise HTTPException(
            status_code=503,
            detail=snap.error or f"Carabiner on {client.address} has not reported the session yet",
        )
    if snap.start_us is None or snap.bpm is None:
        raise HTTPException(status_code=503, detail=f"Carabiner on {client.address} sent a status without :start/:bpm")
    beat = beat_at_time(snap.start_us, snap.bpm, now_us)
    base.update(
        connected=True,
        peers=snap.peers,
        bpm=snap.bpm,
        start_us=snap.start_us,
        beat=beat,
        phase=phase_of(beat, DEFAULT_QUANTUM),
        playing=snap.playing,
    )
    return base


@router.get("/clock", response_model=LinkClockOut)
def api_link_clock(request: Request) -> dict[str, Any]:
    """The Link session timeline now. Not joined: enabled false and nulls; joined
    but Carabiner silent: 503 naming the address."""
    _refuse_when_off(request)
    return _clock(request, _client(request))


@router.post("/clock/ping", response_model=LinkPingOut)
def api_link_clock_ping(request: Request) -> dict[str, Any]:
    """Link host time, as fast as possible: the page brackets this with its own
    clock to estimate the offset (min-RTT filtered)."""
    _refuse_when_off(request)
    return {"link_now_us": link_now_us()}


@router.post("/beat", response_model=LinkClockOut)
def api_link_beat(request: Request, body: LinkBeatIn) -> dict[str, Any]:
    """Map ``beat`` to Link time ``at_link_us``: ``force`` moves every peer's
    timeline (taking ON AIR); otherwise a polite request Link may only honor in phase."""
    _refuse_when_off(request)
    client = _client(request)
    if client is None:
        raise HTTPException(status_code=409, detail='Link is not joined: POST /api/v1/link {"enabled": true} first')
    try:
        client.set_beat_at_time(body.beat, body.at_link_us, body.quantum, body.force)
    except CarabinerUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _clock(request, client)


@router.post("/role", response_model=LinkClockOut)
def api_link_role(request: Request, body: LinkRoleIn) -> dict[str, Any]:
    """LINKROLE-01: ON AIR is a numbered take-over (one past the peer's highest claim), FOLLOWING
    gives the turn up. The page polls the role and acts on a change (ON AIR forces the timeline to
    its master deck's bar), so the CLI, an agent and the button all go through the same rule."""
    _refuse_when_off(request)
    authority = role_authority(request.app)
    if body.role == "on_air":
        authority.take_over()
    elif body.cause == "timeline_jump":
        authority.timeline_jumped(reason=body.reason or "Session timeline jumped", now_s=time.monotonic())
    else:
        authority.follow(body.reason)
    # The role is recorded either way; a silent Carabiner shows in `error`.
    return _clock(request, _client(request), strict=False)


@router.get("/role")
def api_link_role_state(request: Request) -> dict[str, Any]:
    """LINKROLE-01/02: the role authority as the engine holds it: role, take-over number, reason,
    this engine's id, the peer's last claim, and the one peer-liveness verdict."""
    _refuse_when_off(request)
    return role_authority(request.app).snapshot_with_liveness(now_s=time.monotonic())


# ------------------------------------------------------------ transports (LINK-32)

#: Same state key and env var as routes/b2b_peer.py (which imports this module,
#: so it cannot be imported back); tests/webui/test_link_transports.py pins that
#: a PUT /b2b/peer is what this route reads.
_PEER_STATE_KEY = "b2b_peer_config"
_PEER_URL_ENV = "MDT_B2B_PEER_URL"
_HARDWARE_PORTS_TTL_S = 30.0
#: Module caches (dicts, mutated in place): "ports" -> (stamp, ports), "transports" -> (stamp, peer_url, answer).
_CACHE: dict[str, Any] = {}


def _peer_url(request: Request) -> str | None:
    runtime = getattr(request.app.state, _PEER_STATE_KEY, None)
    if isinstance(runtime, dict):
        url = runtime.get("url")
        return url if isinstance(url, str) else None
    return os.environ.get(_PEER_URL_ENV) or None


def _hardware_ports() -> dict[str, str]:
    """networksetup is ~50 ms; the hardware port list only changes on a replug. Linux reads sysfs."""
    now = time.monotonic()
    cached = _CACHE.get("ports")
    if sys.platform.startswith("linux"):
        return linux_hardware_ports()
    if cached is None or now - cached[0] > _HARDWARE_PORTS_TTL_S:
        try:
            text = subprocess.run(
                ["networksetup", "-listallhardwareports"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=True,
                stdin=subprocess.DEVNULL,
            ).stdout
        except (OSError, subprocess.SubprocessError) as exc:
            raise HTTPException(status_code=503, detail=f"networksetup -listallhardwareports failed: {exc}") from exc
        cached = _CACHE["ports"] = (now, parse_hardware_ports(text))
    return cached[1]


class LinkInterfaceOut(BaseModel):
    device: str
    port: str
    ipv4: list[str]
    self_assigned: bool
    netmasks: list[str]


Tri = Literal["yes", "no", "unknown"]


class LinkTransportOut(BaseModel):
    id: Literal["bridge", "wired", "wifi", "internet"]
    label: str
    available: bool
    #: DEPRECATED alias of ``peer_channel`` (the LINK-32 shape); read ``peer_channel`` and ``link``.
    in_use: Tri
    interfaces: list[LinkInterfaceOut]
    #: Peer channel TCP-connect round trip p50 over the rolling window, only on the peer channel's row.
    rtt_ms: float | None
    note: str
    #: Whether the HTTP route to the PEER row's laptop leaves on this path (LINK-50).
    peer_channel: Tri
    #: Whether Ableton Link peers are heard on this path: ``unknown`` when it cannot be measured (LINK-50).
    link: Tri
    #: Distinct Link nodes heard on this path; None when the listener could not run.
    link_nodes: int | None
    link_note: str
    #: Peer channel round trip p90 over the same window as ``rtt_ms`` (LINK-52).
    rtt_p90_ms: float | None
    #: Samples behind ``rtt_ms`` / ``rtt_p90_ms`` (0 when there is no round trip on this row).
    rtt_samples: int


class LinkRttStatsOut(BaseModel):
    p50_ms: float | None
    p90_ms: float | None
    samples: int
    failures: int
    last_error: str | None


class LinkPeerRouteOut(BaseModel):
    peer_url: str | None
    host: str | None
    ip: str | None
    device: str | None
    #: ``internet`` = routed through a gateway beyond the local network; ``vpn`` = a tunnel (Tailscale).
    kind: Literal["bridge", "wired", "wifi", "internet", "vpn"] | None
    #: Rolling p50 (see ``rtt``); kept for LINK-32 clients.
    rtt_ms: float | None
    reason: str
    rtt: LinkRttStatsOut | None
    connect_error: str | None


class LinkReachOut(BaseModel):
    """Where Link itself reaches peers, from a receive-only listener on Link's multicast group (LINK-50)."""

    state: Literal["heard", "none_heard", "unknown"]
    carabiner_connected: bool | None
    carabiner_peers: int | None
    heard_nodes: int | None
    own_nodes: int | None
    devices_heard: list[str]
    reason: str


class LinkTransportWarningOut(BaseModel):
    code: Literal["peer_channel_remote", "local_network_blocked", "link_alone"]
    severity: Literal["warn", "info"]
    #: One short line for the panel.
    text: str
    #: The evidence, for the hover title.
    title: str


class LinkTransportsOut(BaseModel):
    transports: list[LinkTransportOut]
    peer: LinkPeerRouteOut
    link_reach: LinkReachOut
    warnings: list[LinkTransportWarningOut]
    basis: str
    #: Seconds since this answer was measured (answers are cached for a few seconds).
    age_s: float


#: The probe (route + one TCP connect) runs at most this often; the panel polls
#: only while it is open, so a closed panel costs nothing.
_TRANSPORTS_TTL_S = 5.0
_RTT_WINDOW = RttWindow()
#: Started on the first transports request (receive only; never joins the Link session).
_LINK_REACH = LinkReachListener()


def _carabiner_view(request: Request) -> CarabinerView:
    client = _client(request)
    if client is None:
        return CarabinerView(connected=None, peers=None)
    snap = client.snapshot()
    return CarabinerView(connected=snap.connected, peers=snap.peers)


@router.get("/transports", response_model=LinkTransportsOut)
def api_link_transports(request: Request) -> dict[str, Any]:
    """Possible Link paths on this laptop (cable, wired, Wi-Fi, internet) with two separate
    answers per path: ``peer_channel`` (the HTTP route to the PEER row's laptop, with a rolling
    p50/p90 round trip) and ``link`` (where Ableton Link peers are actually heard, ``unknown``
    when that cannot be measured). ``warnings`` carries plain panel copy for a peer channel off
    the local network, a likely macOS Local Network block, and a Link that hears nobody."""
    _refuse_when_off(request)
    peer_url = _peer_url(request)
    now = time.monotonic()
    cached = _CACHE.get("transports")
    if cached is None or cached[1] != peer_url or now - cached[0] > _TRANSPORTS_TTL_S:
        try:
            ports = _hardware_ports()
            interfaces = up_interfaces(ports)
            _LINK_REACH.start()
            _LINK_REACH.join([ip for iface, _kind in interfaces for ip in iface.ipv4])
            answer = build_transports(
                ports,
                peer_url,
                rtt_window=_RTT_WINDOW,
                reach=_LINK_REACH.snapshot(interface_subnets(interfaces), own_ips=local_ipv4_addresses()),
                carabiner=_carabiner_view(request),
                interfaces=interfaces,
            )
            cached = _CACHE["transports"] = (now, peer_url, answer)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {**cached[2], "age_s": round(now - cached[0], 2)}


def measure_link_reach(request: Request) -> dict[str, Any]:
    """B2BMCAST-01: the same receive-only reach answer ``/link/transports`` carries, without the
    peer route probe. Starts the listener on first use (it reads ``unknown`` for its warm-up)."""
    ports = _hardware_ports()
    interfaces = up_interfaces(ports)
    _LINK_REACH.start()
    _LINK_REACH.join([ip for iface, _kind in interfaces for ip in iface.ipv4])
    out = link_reach(
        _LINK_REACH.snapshot(interface_subnets(interfaces), own_ips=local_ipv4_addresses()), _carabiner_view(request)
    )
    return {"state": out.state, "heard_nodes": out.heard_nodes, "reason": out.reason}
