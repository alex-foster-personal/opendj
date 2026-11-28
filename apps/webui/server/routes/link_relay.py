"""B2BRELAY-01..04: the Link relay's status route and its lifecycle on the engine.

``GET /api/v1/link/relay`` answers whether the relay is engaged and why, its mode (``lead`` on
the ON AIR laptop, ``follow`` on the FOLLOWING one), the clock estimate (offset, skew, round
trip, samples), the follower's bar-phase error and the age of the last sync. 403 while
``link.tempo_sync`` is off. Parity: MCP ``link_relay``, CLI ``opendj link_relay``.

The relay itself (``apps/b2b_sync/link_relay.py``) starts with the engine when the flag is on
(or on the first GET), answers the partner on the B2B door, and engages only on the multicast
detector's ``multicast_blocked`` verdict (``routes/b2b_multicast.py``), evaluated here with the
same functions the detector's route uses. ADR-0129.
"""

from __future__ import annotations

import threading
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, Request
from pydantic import BaseModel

from apps.ableton_link.carabiner import CarabinerClient
from apps.ableton_link.multicast_diagnosis import CFG as MCAST_CFG
from apps.ableton_link.multicast_diagnosis import diagnose_link
from apps.b2b_sync.http import LinkRelay
from apps.b2b_transport.contract import PairedChannel
from apps.b2b_transport.http import InternetService, LanChannel, SealedChannelSession

from .b2b_multicast import _local_link, _reach, probe_paired_channel
from .b2b_pairing import service_for
from .b2b_peer import INTERNET_SERVICE_KEY, _kept_client
from .link_tempo import _RELAY_KEY, _STATE_KEY, LINK_FLAG_ID, _refuse_when_off, role_authority

router = APIRouter(prefix="/link", tags=["link"])
MOUNT_UNDER_API_PREFIX = True

_INIT_LOCK = threading.Lock()


class RelayVerdictOut(BaseModel):
    #: The multicast detector's Link verdict the relay last read (``multicast_blocked`` engages it).
    state: str
    reason: str
    #: Seconds since that verdict was measured.
    age_s: float


class RelayLocalOut(BaseModel):
    role: Literal["on_air", "following"]
    joined: bool
    connected: bool
    #: Link peers this laptop's Carabiner counts; any above 0 stands the relay down.
    peers: int | None
    bpm: float | None


class RelayPeerOut(BaseModel):
    url: str | None
    role: str
    engaged: bool
    peers: int | None
    #: The partner's tempo in its own wire clock.
    bpm: float | None
    #: Seconds since its last state answer.
    age_s: float


class RelayClockOut(BaseModel):
    #: Partner Link time minus this laptop's, ms (the skew-corrected median estimate).
    offset_ms: float
    #: The slewed offset the relay applies, ms.
    applied_offset_ms: float | None
    #: How much faster the partner's clock runs, ppm.
    skew_ppm: float
    skew_ready: bool
    skew_clamped: bool
    #: Relay ping round trip, median over the last 60 s, ms.
    rtt_ms: float
    rtt_min_ms: float
    samples: int
    #: Times the applied offset stepped instead of slewing.
    steps: int


class RelayInjectedOut(BaseModel):
    offset_s: float
    skew_ppm: float
    #: Link time (us) the skew is measured from: wire = local + offset + (local - ref) * skew.
    ref_us: float


class LinkRelayOut(BaseModel):
    running: bool
    #: B2BNET-15: the paired channel the relay talks over; None while not paired either way.
    channel: Literal["lan", "internet"] | None
    engaged: bool
    #: 1 while engaged with the partner heard recently; the page adds it to Link's peer count.
    relay_peers: int
    reason: str
    engaged_for_s: float | None
    mode: Literal["idle", "lead", "follow", "clash", "no_on_air"]
    sync: Literal["none", "locking", "locked", "drifting", "holding"]
    verdict: RelayVerdictOut | None
    local: RelayLocalOut
    peer: RelayPeerOut | None
    clock: RelayClockOut | None
    #: Follower bar-phase error at the last alignment, ms (local minus ON AIR).
    phase_error_ms: float | None
    target_bpm: float | None
    #: Seconds since the follower last confirmed or corrected its timeline.
    last_sync_age_s: float | None
    counts: dict[str, int]
    last_error: str | None
    #: Test rigs only (``MDT_B2B_RELAY_INJECT_CLOCK``): the transform on this laptop's relay answers.
    injected_clock: RelayInjectedOut | None


# ---------------------------------------------------------------- wiring


def _flag_on(app: FastAPI) -> bool:
    store = getattr(app.state, "feature_flags", None)
    return store is not None and bool(store.enabled(LINK_FLAG_ID))


def _scope_request(app: FastAPI) -> Request:
    """The detector's helpers read ``request.app``; the relay's own thread has no request."""
    return Request({"type": "http", "app": app, "method": "GET", "path": "/", "headers": []})


def _verdict(app: FastAPI) -> tuple[str, str]:
    request = _scope_request(app)
    channel = probe_paired_channel(app)
    verdict = diagnose_link(channel, _local_link(request), _reach(request), MCAST_CFG.HOLD_S)
    return verdict.state, verdict.reason


def _relay_channel(app: FastAPI, session: SealedChannelSession) -> PairedChannel | None:
    """B2BNET-15: the relay's partner: the LAN pairing record first, else a live internet pairing
    (its sealed frames then ride inside the relay room's own Noise session)."""
    record = service_for(app).record
    if record is not None:
        return session.wrap(LanChannel(record.peer_url, record.token, _kept_client()))
    internet = getattr(app.state, INTERNET_SERVICE_KEY, None)
    raw = internet.paired_channel() if isinstance(internet, InternetService) else None
    return session.wrap(raw) if raw is not None else None


def _client(app: FastAPI) -> CarabinerClient | None:
    client = getattr(app.state, _STATE_KEY, None)
    return client if isinstance(client, CarabinerClient) else None


def _role(app: FastAPI) -> str:
    return role_authority(app).role


def relay_for(app: FastAPI) -> LinkRelay:
    """The engine's one relay, started and attached to the pairing door on first use."""
    with _INIT_LOCK:
        relay = getattr(app.state, _RELAY_KEY, None)
        if not isinstance(relay, LinkRelay):
            session = SealedChannelSession()
            relay = LinkRelay(
                client=lambda: _client(app),
                role=lambda: _role(app),
                peer=lambda: _relay_channel(app, session),
                verdict=lambda: _verdict(app),
                enabled=lambda: _flag_on(app),
            )
            setattr(app.state, _RELAY_KEY, relay)
        service_for(app).relay = relay
        relay.start()
        return relay


def start_on_boot(app: FastAPI) -> None:
    if _flag_on(app) and getattr(app.state, "port", None):
        relay_for(app)


def shutdown(app: FastAPI) -> None:
    relay = getattr(app.state, _RELAY_KEY, None)
    if isinstance(relay, LinkRelay):
        relay.stop()


# ---------------------------------------------------------------- route


@router.get("/relay", response_model=LinkRelayOut)
def api_link_relay(request: Request) -> dict[str, Any]:
    """The Link relay: engaged only while the network blocks Link multicast between paired
    laptops (and never while Link counts a peer); ON AIR leads, FOLLOWING aligns its own Link."""
    _refuse_when_off(request)
    return relay_for(request.app).status()
