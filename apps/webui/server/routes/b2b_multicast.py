"""B2BMCAST-01..05: is the network blocking the multicast Link and Nearby need?

``GET /api/v1/b2b/multicast`` answers the diagnosis (``apps/ableton_link/multicast_diagnosis.py``):
a Link verdict, a Nearby verdict, the peer channel probe behind them, and the panel's
``message`` (copy and fixes) or null. ``GET /api/v1/b2b/multicast/self`` is this laptop's own
Link and Nearby state, served to the paired partner through the B2B door so ITS diagnosis can
tell "the network blocks Link" from "Link is off over there". Both answer 403 while the
``link.tempo_sync`` flag is off. Parity: MCP ``b2b_multicast``, CLI ``opendj b2b_multicast``.
"""

from __future__ import annotations

import threading
from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from apps.ableton_link.multicast_diagnosis import (
    CFG,
    LocalLink,
    NearbyEvidence,
    NearbyHold,
    PeerChannel,
    ReachEvidence,
    diagnose_link,
    diagnosis_answer,
    probe_peer_channel,
)
from apps.b2b_pairing.b2b_nearby import NearbyService

from .b2b_pairing import service_for
from .b2b_peer import _machine_label, peer_channel
from .link_tempo import _client, _refuse_when_off, measure_link_reach

router = APIRouter(prefix="/b2b", tags=["link"])
MOUNT_UNDER_API_PREFIX = True

_NEARBY_KEY = "b2b_nearby_service"  # routes/b2b_nearby.py owns it; read here, never created
_HOLD_KEY = "b2b_multicast_nearby_hold"
_HOLD_LOCK = threading.Lock()


class B2bLinkFactsOut(BaseModel):
    #: This laptop has joined Link (LINK pressed).
    enabled: bool
    #: Carabiner is answering.
    connected: bool
    #: Other Link peers Carabiner counts; None before its first status line.
    peers: int | None
    #: Seconds since Carabiner's first status line on this connection.
    connected_for_s: float | None


class B2bNearbyListedOut(BaseModel):
    #: This laptop is advertising itself on Nearby (Bonjour).
    listed: bool


class B2bMulticastSelfOut(BaseModel):
    label: str
    link: B2bLinkFactsOut
    nearby: B2bNearbyListedOut


class B2bPeerChannelOut(BaseModel):
    #: ``up`` = the partner answered HTTP (unicast works); ``none`` = no partner configured.
    state: Literal["up", "down", "none"]
    url: str | None
    source: str
    http_status: int | None
    #: Round trip of the self-report GET, ms.
    rtt_ms: float | None
    report: Literal["known", "refused", "old_peer", "link_flag_off", "bad_answer"] | None
    reason: str


class B2bPeerFactsOut(BaseModel):
    label: str | None
    link: B2bLinkFactsOut
    nearby: B2bNearbyListedOut


class B2bVerdictOut(BaseModel):
    state: str
    reason: str
    #: How long the failing condition has held (0 Link peers / partner not listed), seconds.
    for_s: float | None
    #: ``hold_s - for_s`` while ``waiting``.
    remaining_s: float | None


class B2bLinkVerdictOut(B2bVerdictOut):
    state: Literal[  # type: ignore[assignment]
        "ok",
        "waiting",
        "multicast_blocked",
        "local_network_blocked",
        "link_off_remote",
        "link_off_local",
        "no_peer",
        "peer_unreachable",
        "unknown",
    ]


class B2bNearbyVerdictOut(B2bVerdictOut):
    state: Literal[  # type: ignore[assignment]
        "ok",
        "waiting",
        "multicast_blocked",
        "nearby_off_remote",
        "nearby_off_local",
        "not_paired",
        "peer_unreachable",
        "unknown",
    ]


class B2bMulticastMessageOut(BaseModel):
    code: Literal["multicast_blocked", "link_off_remote"]
    severity: Literal["warn", "info"]
    headline: str
    text: str
    fixes: list[str]
    #: The evidence, for the hover title.
    title: str


class B2bMulticastOut(BaseModel):
    #: Seconds of 0 Link peers (or a missing Nearby partner) before the network is named.
    hold_s: float
    peer_channel: B2bPeerChannelOut
    peer: B2bPeerFactsOut | None
    link: B2bLinkVerdictOut
    nearby: B2bNearbyVerdictOut
    message: B2bMulticastMessageOut | None


# ---------------------------------------------------------------- local evidence


def _nearby_service(request: Request) -> NearbyService | None:
    service = getattr(request.app.state, _NEARBY_KEY, None)
    return service if isinstance(service, NearbyService) else None


def probe_paired_channel(app: Any) -> PeerChannel:
    """B2BNET-15: probe the partner's self report over its paired channel (LAN door or internet
    relay), so "unicast works but Link does not" is judged the same way on either path."""
    channel, source = peer_channel(app)
    if channel is None:
        return probe_peer_channel(None, None, source)

    def get(target: str, **kwargs: Any) -> httpx.Response:
        # probe_peer_channel sends its bearer header; the channel carries its own credential.
        return channel.get(target.removeprefix(channel.label), kwargs["timeout"])

    return probe_peer_channel(channel.label, None, source, http_get=get)


def _local_link(request: Request) -> LocalLink:
    client = _client(request)
    if client is None:
        return LocalLink(joined=False, connected=False, peers=None, zero_peers_for_s=None, error=None)
    snap = client.snapshot()
    return LocalLink(True, snap.connected, snap.peers, snap.zero_peers_for_s, snap.error)


def _nearby_hold(request: Request) -> NearbyHold:
    with _HOLD_LOCK:
        hold = getattr(request.app.state, _HOLD_KEY, None)
        if not isinstance(hold, NearbyHold):
            hold = NearbyHold()
            setattr(request.app.state, _HOLD_KEY, hold)
        return hold


def _reach(request: Request) -> ReachEvidence:
    try:
        out = measure_link_reach(request)
    except (HTTPException, RuntimeError, OSError) as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else exc
        return ReachEvidence("unknown", None, f"the interface census failed ({detail})")
    return ReachEvidence(out["state"], out["heard_nodes"], out["reason"])


# ---------------------------------------------------------------- routes


@router.get("/multicast/self", response_model=B2bMulticastSelfOut)
def api_b2b_multicast_self(request: Request) -> dict[str, Any]:
    """This laptop's own Link and Nearby state for the paired partner (no network calls)."""
    _refuse_when_off(request)
    client = _client(request)
    snap = client.snapshot() if client is not None else None
    nearby = _nearby_service(request)
    return {
        "label": _machine_label(request.app.state),
        "link": {
            "enabled": client is not None,
            "connected": bool(snap and snap.connected),
            "peers": snap.peers if snap else None,
            "connected_for_s": snap.connected_for_s if snap else None,
        },
        "nearby": {"listed": nearby is not None and nearby.running()},
    }


@router.get("/multicast", response_model=B2bMulticastOut)
def api_b2b_multicast(request: Request) -> dict[str, Any]:
    """Whether the network blocks the UDP multicast Ableton Link and Nearby need, with the
    evidence. ``link.state`` / ``nearby.state`` are ``multicast_blocked`` only when the partner
    answers over the network (unicast works), reports its own Link joined (Nearby: listed), and
    this laptop still has no Link peer (Nearby: has not seen the partner) for ``hold_s``.
    Anything not measurable is ``unknown`` with the reason. ``message`` is the panel copy."""
    _refuse_when_off(request)
    channel = probe_paired_channel(request.app)
    link = diagnose_link(channel, _local_link(request), _reach(request), CFG.HOLD_S)
    nearby_service = _nearby_service(request)
    discovery = (
        nearby_service.discovery(kick=True)
        if nearby_service is not None
        else {
            "running": False,
            "scanned_at": None,
            "scan_error": None,
            "scan_note": None,
            "partner_listed": None,
        }
    )
    evidence = NearbyEvidence(paired=service_for(request.app).record is not None, **discovery)
    nearby = _nearby_hold(request).observe(channel, evidence)
    return diagnosis_answer(channel, link, nearby, CFG.HOLD_S)
