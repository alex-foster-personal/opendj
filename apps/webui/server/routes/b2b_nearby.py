"""B2BNEAR-02..04: Open DJs nearby, Ask to B2B with Accept / Decline, Reconnect.

- ``GET /api/v1/b2b/nearby[?wait=true]``: this laptop as listed (name, accepting), every
  other Open DJ on this network (name, accepting, remembered, path), and the request this
  laptop is making. Starts the Bonjour listing on first call; ``wait`` blocks for a fresh scan.
- ``PUT /api/v1/b2b/nearby/settings {accepting}``: let nearby Open DJs ask (persisted).
- ``POST /api/v1/b2b/nearby/request {id}`` / ``DELETE``: Ask to B2B / cancel the ask.
- ``GET /api/v1/b2b/nearby/requests``: requests waiting for Accept / Decline here.
- ``POST /api/v1/b2b/nearby/requests/{request_id}/accept``: pair with the asker (answers the
  pairing status); ``.../decline``: the asker learns only ``declined``.
- ``POST /api/v1/b2b/nearby/reconnect {id}``: re-verify the remembered partner and refresh
  its address, no code and no prompt; refused ``not_remembered`` if either side forgot.

Every route answers 403 while ``link.tempo_sync`` is off. Refusals carry a named ``code``
(``not_nearby`` 404, ``not_accepting`` 403/409, ``rate_limited`` / ``busy`` 429,
``request_pending`` 409, ``no_request`` 404, ``not_remembered`` 403/409, ``not_paired`` 409,
``mdns_unavailable`` 501, ``peer_unreachable`` 502). ADR-0153-b2b-nearby-and-tabs.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel

from apps.b2b_pairing.b2b_nearby import NearbyService
from apps.b2b_pairing.b2b_pairing import PairingError
from apps.b2b_pairing.b2b_readdress import PeerWatch

from .b2b_pairing import B2bPairingOut, _status, paired_status, service_for
from .link_tempo import LINK_FLAG_ID, _hardware_ports, _refuse_when_off

router = APIRouter(prefix="/b2b/nearby", tags=["link"])
MOUNT_UNDER_API_PREFIX = True

_LOG = logging.getLogger(__name__)
_SERVICE_KEY = "b2b_nearby_service"
_WATCH_KEY = "b2b_peer_watch"
_INIT_LOCK = threading.Lock()


class B2bNearbyMeOut(BaseModel):
    device_id: str
    label: str
    accepting: bool
    #: True while this laptop is advertised on Bonjour.
    listed: bool
    door_port: int


class B2bNearbyPeerOut(BaseModel):
    #: The other engine's pairing device id (per boot); the key for request / reconnect.
    id: str
    label: str
    accepting: bool
    #: Both laptops hold the same pairing: offer Reconnect, not Ask.
    remembered: bool
    address: str | None
    path: str | None
    #: This laptop's interface that address answered on; ``path`` names that interface's kind.
    via: str | None
    port: int


class B2bOutgoingOut(BaseModel):
    id: str
    to_id: str
    to_label: str
    state: Literal["pending", "accepted", "declined", "expired", "cancelled", "failed"]
    detail: str | None
    created_at: str
    path: str
    expires_in_s: float


class B2bNearbyOut(BaseModel):
    me: B2bNearbyMeOut
    nearby: list[B2bNearbyPeerOut]
    scanned_at: str | None
    scanning: bool
    #: Why the last scan failed, including "scan timed out after N s" (B2BNEAR-06).
    scan_error: str | None
    #: Why the last scan's list may be incomplete (a loaded machine, instances that did not answer).
    scan_note: str | None
    outgoing: B2bOutgoingOut | None
    incoming_count: int


class B2bIncomingOut(BaseModel):
    id: str
    from_id: str
    from_label: str
    source_ip: str
    received_at: str
    expires_in_s: float
    #: Accepting replaces this pairing (one remembered partner per laptop).
    replaces_peer_label: str | None


class B2bIncomingListOut(BaseModel):
    accepting: bool
    requests: list[B2bIncomingOut]


class B2bDeclineOut(BaseModel):
    declined: bool
    asker_told: bool
    from_label: str


class B2bNearbyTargetIn(BaseModel):
    id: str


class B2bNearbySettingsIn(BaseModel):
    accepting: bool


def nearby_for(app: FastAPI) -> NearbyService:
    with _INIT_LOCK:
        service = getattr(app.state, _SERVICE_KEY, None)
        if not isinstance(service, NearbyService):
            service = NearbyService(service_for(app), Path(app.state.state_db_path).parent, _hardware_ports)
            setattr(app.state, _SERVICE_KEY, service)
        return service


def _flag_on(app: FastAPI) -> bool:
    store = getattr(app.state, "feature_flags", None)
    return store is not None and bool(store.enabled(LINK_FLAG_ID))


def watch_for(app: FastAPI) -> PeerWatch:
    """B2BREADDR-01: the engine's one peer watch, running. It does nothing while the Link flag is
    off or no LAN pairing exists."""
    nearby = nearby_for(app)
    with _INIT_LOCK:
        watch = getattr(app.state, _WATCH_KEY, None)
        if not isinstance(watch, PeerWatch):
            watch = PeerWatch(nearby.pairing, nearby, enabled=lambda: _flag_on(app))
            setattr(app.state, _WATCH_KEY, watch)
    watch.start()
    return watch


def start_on_boot(app: FastAPI) -> None:
    """Lifespan start: a laptop that remembers a partner is listed so the partner can Reconnect,
    and the peer watch runs so a partner that changes address is found again (B2BREADDR-01)."""
    if not _flag_on(app) or not getattr(app.state, "port", None):
        return
    watch_for(app)
    if service_for(app).record is not None:
        try:
            nearby_for(app).start()
        except PairingError as exc:  # boot must not fail on it; GET /b2b/nearby raises the same code on demand
            _LOG.warning("b2b nearby not listed at boot: %s %s", exc.code, exc)


def shutdown(app: FastAPI) -> None:
    watch = getattr(app.state, _WATCH_KEY, None)
    if isinstance(watch, PeerWatch):
        watch.stop()
    service = getattr(app.state, _SERVICE_KEY, None)
    if isinstance(service, NearbyService):
        service.stop()


def _run(request: Request, action: str, *args: Any) -> dict[str, Any]:
    _refuse_when_off(request)
    service = nearby_for(request.app)
    if getattr(request.app.state, "port", None):
        watch_for(request.app)  # the flag was turned on after boot: the watch starts with the first nearby call
    try:
        result: dict[str, Any] = getattr(service, action)(*args)
    except PairingError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)}) from exc
    return result


@router.get("", response_model=B2bNearbyOut)
def api_b2b_nearby(request: Request, wait: bool = False) -> dict[str, Any]:
    return _run(request, "snapshot", wait)


@router.put("/settings", response_model=B2bNearbyOut)
def api_b2b_nearby_settings(request: Request, body: B2bNearbySettingsIn) -> dict[str, Any]:
    return _run(request, "set_accepting", body.accepting)


@router.post("/request", response_model=B2bNearbyOut)
def api_b2b_nearby_request(request: Request, body: B2bNearbyTargetIn) -> dict[str, Any]:
    return _run(request, "request", body.id)


@router.delete("/request", response_model=B2bNearbyOut)
def api_b2b_nearby_request_cancel(request: Request) -> dict[str, Any]:
    return _run(request, "cancel_request")


@router.get("/requests", response_model=B2bIncomingListOut)
def api_b2b_nearby_incoming(request: Request) -> dict[str, Any]:
    return _run(request, "incoming")


@router.post("/requests/{request_id}/accept", response_model=B2bPairingOut)
def api_b2b_nearby_accept(request: Request, request_id: str) -> dict[str, Any]:
    _run(request, "accept", request_id)
    # B2BBOOTH-16134: accepting a nearby ask pairs, and pairing opens the shared booth.
    return paired_status(request)


@router.post("/requests/{request_id}/decline", response_model=B2bDeclineOut)
def api_b2b_nearby_decline(request: Request, request_id: str) -> dict[str, Any]:
    return _run(request, "decline", request_id)


@router.post("/reconnect", response_model=B2bPairingOut)
def api_b2b_nearby_reconnect(request: Request, body: B2bNearbyTargetIn) -> dict[str, Any]:
    _run(request, "reconnect", body.id)
    return _status(service_for(request.app))
