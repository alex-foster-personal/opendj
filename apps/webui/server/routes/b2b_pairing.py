"""B2BPAIR-01..03: B2B invite / accept / forget, one short code and one input.

- ``POST /api/v1/b2b/invite``: open an invite; answers the code (``K7Q-4MX``), its
  countdown and the attempts left. Advertises on Bonjour and opens the LAN door.
- ``DELETE /api/v1/b2b/invite``: cancel it.
- ``POST /api/v1/b2b/accept {code}``: find the inviting laptop on the LAN, pair with the
  code (SPAKE2), store the shared token. Answers the pairing status with ``path``.
- ``GET /api/v1/b2b/pairing``: paired?, with whom, which path, door and invite state, this
  engine's ``device_id`` (the take-over tie-break key), and ``peer_state`` (B2BREADDR-05:
  ``connected``, ``searching`` while the partner is being looked for, ``readdressed`` once it was
  found at a new address, with the old and the new address).
- ``DELETE /api/v1/b2b/pairing``: Forget, deleting the stored token on this laptop.

The pairing persists across engine restarts and feeds the same peer config the PEER row,
shouts and LINK PATHS already read. Internet pairing is not implemented (see PARITY-TODO).
Every route answers 403 while ``link.tempo_sync`` is off. Refusals carry a named ``code``:
``bad_code_format`` 422, ``wrong_code`` 403, ``invite_closed`` 410 (used, cancelled or burned; invites have no timer),
``no_inviter_found`` 404, ``own_invite_code`` 409 (the code this laptop is showing),
``mdns_unavailable`` 501, ``peer_unreachable`` 502.
"""

from __future__ import annotations

import threading
from pathlib import Path
from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel

from apps.ableton_link.link_transports import peer_route
from apps.b2b_pairing.b2b_pairing import PairingError
from apps.b2b_pairing.b2b_service import PairingService

from . import b2b_booth_transfer_hook
from .b2b_peer import _PEER_KEY, PAIRING_SERVICE_KEY, _machine_label
from .link_tempo import _RTT_WINDOW, LINK_FLAG_ID, _hardware_ports, _refuse_when_off

router = APIRouter(prefix="/b2b", tags=["link"])
MOUNT_UNDER_API_PREFIX = True

_SERVICE_KEY = PAIRING_SERVICE_KEY
_INIT_LOCK = threading.Lock()


class B2bAcceptIn(BaseModel):
    code: str
    #: B2BPAIR-16134: the inviter's pairing door as host:port, when Bonjour cannot see it (a VPN).
    address: str | None = None


class B2bInviteStatusOut(BaseModel):
    #: Shown on this laptop's own card (loopback only); an agent-opened invite shows there too.
    code: str
    open: bool
    attempts_left: int


class B2bInviteOut(B2bInviteStatusOut):
    pass


class B2bDoorOut(BaseModel):
    running: bool
    port: int | None
    error: str | None


class B2bBoothStartOut(BaseModel):
    """B2BBOOTH-16134: what pairing did to the shared booth (it opens it when b2b.shared_booth is on)."""

    started: bool
    code: str | None
    message: str | None


class B2bPairingOut(BaseModel):
    #: This engine's pairing device id (a new one each engine start). M-72: two laptops that
    #: take over at the same Link microsecond keep the lower id ON AIR, so both agree.
    device_id: str
    paired: bool
    peer_label: str | None
    role: Literal["inviter", "joiner"] | None
    paired_at: str | None
    peer_url: str | None
    #: Joiner side: the path of the Bonjour answer pairing chose (cable bridge first).
    selected_path: str | None
    #: The LINK PATHS kind the peer is reached over (bridge, wired, wifi, vpn), null = unknown.
    path: str | None
    path_reason: str | None
    door: B2bDoorOut
    invite: B2bInviteStatusOut | None
    mdns_available: bool
    #: B2BBOOTH-16134: set by a pairing that just completed (accept); null on a plain read.
    booth_start: B2bBoothStartOut | None = None
    #: B2BREADDR-05: ``connected`` = the partner answers where the record says; ``searching`` =
    #: it stopped answering there and this laptop is looking for it; ``readdressed`` = it was
    #: found, and proven, at a new address. Null with no LAN pairing.
    peer_state: Literal["connected", "searching", "readdressed"] | None
    #: ``host:port`` of the partner's door as the record holds it now.
    peer_address: str | None
    #: The address before the last readdress; null until one happened.
    peer_previous_address: str | None
    #: UTC time ``peer_state`` last changed.
    peer_state_since: str | None
    #: One plain sentence for the state, null when connected.
    peer_state_detail: str | None
    #: Seconds this laptop has been searching; null unless ``searching``.
    peer_search_s: float | None
    #: Seconds from the partner's last answer at the old address to its proof at the new one.
    peer_recovery_s: float | None
    #: Rounds of dials (stored address, then every nearby instance with the pairing tag) this search.
    peer_search_attempts: int
    #: Doors that answered this pairing's search and could not prove the token: never adopted.
    peer_refused: int


def service_for(app: FastAPI) -> PairingService:
    with _INIT_LOCK:
        service = getattr(app.state, _SERVICE_KEY, None)
        if not isinstance(service, PairingService):

            def set_peer(config: dict[str, Any] | None) -> None:
                current = getattr(app.state, _PEER_KEY, None)
                if config is not None:
                    setattr(app.state, _PEER_KEY, config)
                elif isinstance(current, dict) and current.get("source") == "paired":
                    delattr(app.state, _PEER_KEY)

            service = PairingService(
                state_dir=Path(app.state.state_db_path).parent,
                engine_port=lambda: int(app.state.port),
                label=_machine_label(app.state),
                set_peer=set_peer,
                hardware_ports=_hardware_ports,
            )
            setattr(app.state, _SERVICE_KEY, service)
        return service


def restore_on_boot(app: FastAPI) -> None:
    """Lifespan start: reopen a saved pairing, only when the Link flag is on."""
    store = getattr(app.state, "feature_flags", None)
    if store is not None and store.enabled(LINK_FLAG_ID) and getattr(app.state, "port", None):
        service_for(app).restore()


def shutdown(app: FastAPI) -> None:
    service = getattr(app.state, _SERVICE_KEY, None)
    if isinstance(service, PairingService):
        service.shutdown()


def _status(service: PairingService) -> dict[str, Any]:
    status = service.status()
    if status["peer_url"]:
        route = peer_route(status["peer_url"], _hardware_ports(), _RTT_WINDOW)
        status["path"], status["path_reason"] = route.kind, route.reason
    else:
        status["path"], status["path_reason"] = None, None
    return status


_PAIRED_HOOKS_KEY = "b2b_paired_hooks"

PairedHook = Callable[[FastAPI], dict[str, Any]]


def on_paired(app: FastAPI, hook: PairedHook) -> None:
    """B2BBOOTH-16134: run ``hook`` each time this laptop completes a pairing (the booth registers here,
    so pairing needs no import of it). Registered once per app."""
    hooks: list[PairedHook] = getattr(app.state, _PAIRED_HOOKS_KEY, None) or []
    if hook not in hooks:
        hooks.append(hook)
    setattr(app.state, _PAIRED_HOOKS_KEY, hooks)


def notify_paired(app: FastAPI) -> dict[str, Any] | None:
    """Run the paired hooks; the last answer (the booth start) rides on the accept response."""
    answer: dict[str, Any] | None = None
    for hook in getattr(app.state, _PAIRED_HOOKS_KEY, None) or []:
        answer = hook(app)
    return answer


def paired_status(request: Request) -> dict[str, Any]:
    """The pairing status after an accept, with what the paired hooks did."""
    booth_start = notify_paired(request.app)
    return {**_status(service_for(request.app)), "booth_start": booth_start}


def _run(request: Request, action: str, *args: Any) -> dict[str, Any]:
    _refuse_when_off(request)
    service = service_for(request.app)
    try:
        result: dict[str, Any] = getattr(service, action)(*args)
    except PairingError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)}) from exc
    return result


@router.get("/pairing", response_model=B2bPairingOut)
def api_b2b_pairing(request: Request) -> dict[str, Any]:
    _refuse_when_off(request)
    service = service_for(request.app)
    if service.record is not None and service.status()["door"]["running"] is False:
        service.restore()  # flag turned on after boot: open the door now
    return _status(service)


@router.post("/invite", response_model=B2bInviteOut)
def api_b2b_invite(request: Request) -> dict[str, Any]:
    return _run(request, "create_invite")


@router.delete("/invite", response_model=B2bPairingOut)
def api_b2b_invite_cancel(request: Request) -> dict[str, Any]:
    _run(request, "cancel_invite")
    return _status(service_for(request.app))


@router.post("/accept", response_model=B2bPairingOut)
def api_b2b_accept(request: Request, body: B2bAcceptIn) -> dict[str, Any]:
    _run(request, "accept", body.code, body.address)
    return paired_status(request)


@router.delete("/pairing", response_model=B2bPairingOut)
def api_b2b_forget(request: Request) -> dict[str, Any]:
    _run(request, "forget")
    b2b_booth_transfer_hook.close(request, "pairing forgotten")  # B2BBOOTH-46 hook: delete booth-received files
    return _status(service_for(request.app))
