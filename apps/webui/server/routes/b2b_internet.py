"""B2BNET-02..05: B2B pairing over the internet through the relay, and door messages over it.

- ``GET /api/v1/b2b/internet``: the relay URL in force (or why there is none), the internet
  pairing, the open invite and the sealed channel's state.
- ``POST /api/v1/b2b/internet/invite``: ask the relay for a nameplate and open an invite;
  answers the code to show (``12-K7Q-4MX``) and the attempts left.
- ``DELETE /api/v1/b2b/internet/invite``: cancel it (the relay frees the nameplate).
- ``POST /api/v1/b2b/internet/accept {code}``: pair with the code through the relay (SPAKE2),
  then open the Noise ``NNpsk0`` channel.
- ``POST /api/v1/b2b/internet/door {method, path, query, body}``: send one door message to the
  partner over the channel; their LAN door handlers answer it.
- ``DELETE /api/v1/b2b/internet/pairing``: Forget the internet partner on this laptop.

The relay URL is ``MDT_B2B_RELAY_URL``; with it unset every action answers 503
``relay_unconfigured`` (no default relay) and ``GET`` reads ``state: unconfigured``.
B2BNET-12: ``state`` / ``state_reason`` name what the pairing is doing (the panel, the CLI and
the MCP tool all read this one field). B2BNET-10: an open invite carries the relay's own
deadline as ``expires_at`` (UTC) and ``expires_in_s``. The LAN routes (``b2b_pairing.py``) are unchanged.
Every route answers 403 while ``link.tempo_sync`` is off. CLI parity: ``opendj b2b_internet``.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from apps.b2b_pairing.b2b_pairing import PairingError
from apps.b2b_transport.contract import InternetState
from apps.b2b_transport.http import InternetService

from .b2b_pairing import service_for as lan_service_for
from .b2b_peer import INTERNET_SERVICE_KEY
from .link_tempo import LINK_FLAG_ID, _refuse_when_off

router = APIRouter(prefix="/b2b/internet", tags=["link"])
MOUNT_UNDER_API_PREFIX = True

_SERVICE_KEY = INTERNET_SERVICE_KEY
_INIT_LOCK = threading.Lock()
#: Ceiling on how long one door message may wait for the partner's answer.
MAX_DOOR_TIMEOUT_S = 30.0


class B2bInternetAcceptIn(BaseModel):
    code: str


class B2bInternetDoorIn(BaseModel):
    method: Literal["GET", "POST"]
    path: str = Field(pattern=r"^/")
    query: str = ""
    body: Any = None
    timeout_s: float = Field(default=10.0, gt=0, le=MAX_DOOR_TIMEOUT_S)


class B2bInternetInviteOut(BaseModel):
    code: str
    open: bool
    attempts_left: int
    state: Literal["open", "paired", "cancelled", "burned", "expired", "relay_lost"]
    error: str | None
    #: B2BNET-10: when the relay closes this invite (its 12 h time-box), UTC ISO 8601.
    expires_at: str
    #: Seconds left until ``expires_at``, never negative.
    expires_in_s: int


class B2bInternetChannelOut(BaseModel):
    connected: bool
    peer_present: bool
    #: This laptop's socket to the relay room is open (a sealed session may not be up yet).
    relay_connected: bool
    #: UTC ISO time the current sealed session came up; None while there is none.
    connected_since: str | None
    sessions_established: int
    frames_rejected: int
    last_error: str | None
    #: B2BNET-16: relay room frames and bytes sent and received by this side since the engine started.
    frames_sent: int
    bytes_sent: int
    frames_received: int
    bytes_received: int


class B2bInternetOut(BaseModel):
    relay_url: str | None
    relay_error: str | None
    device_id: str
    paired: bool
    role: Literal["inviter", "joiner"] | None
    peer_label: str | None
    paired_at: str | None
    invite: B2bInternetInviteOut | None
    channel: B2bInternetChannelOut | None
    restore_error: str | None
    state: InternetState
    #: Why, in words (names the setting, the relay error or the expiry); None when nothing to add.
    state_reason: str | None


class B2bInternetDoorOut(BaseModel):
    status: int
    content_type: str
    body: Any


def service_for(app: FastAPI) -> InternetService:
    with _INIT_LOCK:
        service = getattr(app.state, _SERVICE_KEY, None)
        if not isinstance(service, InternetService):
            service = InternetService(
                state_dir=Path(app.state.state_db_path).parent,
                lan=lan_service_for(app),
                engine_url=lambda: f"http://127.0.0.1:{int(app.state.port)}",
            )
            setattr(app.state, _SERVICE_KEY, service)
        return service


def restore_on_boot(app: FastAPI) -> None:
    """Lifespan start: reopen a saved internet pairing's channel, only with the Link flag on."""
    store = getattr(app.state, "feature_flags", None)
    if store is not None and store.enabled(LINK_FLAG_ID) and getattr(app.state, "port", None):
        service = service_for(app)
        if service.pairing is not None:
            service.restore()


def shutdown(app: FastAPI) -> None:
    service = getattr(app.state, _SERVICE_KEY, None)
    if isinstance(service, InternetService):
        service.shutdown()


def _run(request: Request, action: str, *args: Any) -> dict[str, Any]:
    _refuse_when_off(request)
    service = service_for(request.app)
    try:
        result: dict[str, Any] = getattr(service, action)(*args)
    except PairingError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)}) from exc
    return result


@router.get("", response_model=B2bInternetOut)
def api_b2b_internet(request: Request) -> dict[str, Any]:
    return _run(request, "status")


@router.post("/invite", response_model=B2bInternetInviteOut)
def api_b2b_internet_invite(request: Request) -> dict[str, Any]:
    return _run(request, "create_invite")


@router.delete("/invite", response_model=B2bInternetOut)
def api_b2b_internet_invite_cancel(request: Request) -> dict[str, Any]:
    return _run(request, "cancel_invite")


@router.post("/accept", response_model=B2bInternetOut)
def api_b2b_internet_accept(request: Request, body: B2bInternetAcceptIn) -> dict[str, Any]:
    return _run(request, "accept", body.code)


@router.post("/door", response_model=B2bInternetDoorOut)
def api_b2b_internet_door(request: Request, body: B2bInternetDoorIn) -> dict[str, Any]:
    return _run(request, "door", body.method, body.path, body.query, body.body, body.timeout_s)


@router.delete("/pairing", response_model=B2bInternetOut)
def api_b2b_internet_forget(request: Request) -> dict[str, Any]:
    return _run(request, "forget")
