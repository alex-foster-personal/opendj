"""B2BBOOTH-15..19, B2BBOOTH-90..96: the shared booth over HTTP. The authority itself is the engine's
``apps.b2b_booth.booth.Booth``; this module is its surface and its wiring.

Contract: private-path-redacted v3, "Engine surface (agent parity)".

- ``GET    /api/v1/b2b/booth``: state, epoch, side, role, seq, settings, units, decks, counters, lanes.
- ``POST   /api/v1/b2b/booth/start {audio_laptop?: this|partner}``: the front door (B2BBOOTH-121),
  what "Start shared booth" presses on either laptop: open this laptop's side (its pairing role)
  AND ask the partner's engine to open the other (``POST /b2b-booth/invite`` on the paired door),
  the audio laptop defaulting to this one. 409 ``not_paired`` / ``no_peer`` / ``already_open``;
  502 ``peer_refused`` names the partner's reason (the partner opens first, so nothing opened here).
- ``POST   /api/v1/b2b/booth/open {side?}``: open as the inviter (mints the epoch) or join; side
  defaults to this laptop's pairing role. 409 ``no_peer`` with no partner to reach.
- ``DELETE /api/v1/b2b/booth``: propose ``end`` (it ends the booth on both laptops) and close.
- ``POST   /api/v1/b2b/booth/intent``: ``{kind: op, op}`` or ``{kind: control, unit, ctl, value}``
  from the page, the CLI or MCP; 200 accepted, 409 with the engine's refusal reason, 422 a shape.
- ``PUT    /api/v1/b2b/booth/settings {lock_half_on_turn?, audio_laptop?, two_outputs?}``.
- ``POST   /api/v1/b2b/booth/position``: the audio laptop page's position samples.
- ``GET    /api/v1/b2b/booth/log?since=N``: the committed log of this epoch.
- ``WS     /api/v1/b2b/booth/stream``: the localhost push to this laptop's page; the first frame is
  the snapshot (B2BBOOTH-99: every committed op, controls, positions, settings, units, and each
  deck's applied state with this laptop's track resolution), then every committed op, control,
  position, settings, units, decks (a resolution changed), state and refusal.
- ``POST   /api/v1/b2b/booth/quality``: the page's S4 tap drain (this laptop's page only, loopback);
  ``GET`` returns the kept drains merged (what ``scripts.booth_alignment_report real`` reads);
  ``DELETE`` empties the ring (B2BBOOTH-98).
- Door ``POST /b2b-booth/ops|ctl``: the partner engine's lanes (``b2b_door.answer_booth``).
- Door ``POST /b2b-booth/invite``: the partner pressed Start; this engine opens the other side
  (``accept_invite``), refused 403 while the flag is off and 409 when the pairing role disagrees.

Engine-to-engine transport (contract v3 "Engine-to-engine channel"): the paired door. The LAN
door (the peer URL and token the pairing set, or ``PUT /b2b/peer``) over two kept-alive
connections, one per lane, so a stalled ops POST never holds a control; otherwise the internet
relay door (``InternetService.door``). ``apps.b2b_booth`` imports neither: they are wired here.
On the LAN door the booth also gets a sealed UDP datagram channel (B2BBOOTH-97,
``apps.b2b_transport.datagram``) keyed from the pairing token; the internet relay door has none.

Every route answers 403 with the reason while ``link.tempo_sync`` or ``b2b.shared_booth`` is
off; the stream refuses its handshake (HTTP 403) then.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import threading
from typing import Any, Literal

import httpx
from fastapi import APIRouter, FastAPI, HTTPException, Query, Request, WebSocket
from pydantic import BaseModel, ConfigDict
from starlette.websockets import WebSocketDisconnect

from apps.b2b_booth import booth
from apps.b2b_booth.protocol import INVITE_PATH, BoothError, Lane, other_side
from apps.b2b_booth.quality import MAX_POST_BYTES, QualityRing
from apps.b2b_transport.http import DatagramError, DatagramSocket

from . import b2b_booth_transfer_hook, b2b_pairing
from .b2b_peer import PAIRING_SERVICE_KEY, _peer_config, lan_host_for_media
from .link_tempo import LINK_DISABLED, LINK_FLAG_ID, _refuse_when_off

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/b2b/booth", tags=["link"])
MOUNT_UNDER_API_PREFIX = True

SHARED_BOOTH_FLAG_ID = "b2b.shared_booth"
BOOTH_DOOR_PREFIX = "/b2b-booth/"
_BOOTH_KEY = "b2b_booth"
_CLIENTS_KEY = "b2b_booth_lane_clients"
_INTERNET_KEY = "b2b_internet_service"
_QUALITY_KEY = "b2b_booth_quality"
_LOCK = threading.Lock()
#: One stream's queue; a page that falls this far behind is closed (1013) and resubscribes to a snapshot.
STREAM_QUEUE = 2048
SLOW_CONSUMER_CODE = 1013
MAX_INTENT_BYTES = 64 * 1024
#: Lane POST timeouts over the internet relay door, as a multiple of the LAN ones (3 s ops, 1.5 s ctl).
INTERNET_TIMEOUT_SCALE = 4.0
_DISABLED = {
    "code": "shared_booth_off",
    "message": "The shared booth is off in this build (feature flag b2b.shared_booth is off)",
}


class OpenIn(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    side: Literal["inviter", "joiner"] | None = None


class StartIn(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    #: Which laptop plays the room (B2BBOOTH-121): the one pressing Start by default.
    audio_laptop: Literal["this", "partner"] = "this"


class SettingsIn(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    lock_half_on_turn: bool | None = None
    audio_laptop: Literal["inviter", "joiner"] | None = None
    two_outputs: bool | None = None


def _off_reason(app: FastAPI) -> dict[str, str] | None:
    store = getattr(app.state, "feature_flags", None)
    if store is None or not store.enabled(LINK_FLAG_ID):
        return LINK_DISABLED
    if not store.enabled(SHARED_BOOTH_FLAG_ID):
        return _DISABLED
    return None


def _refuse(request: Request) -> None:
    _refuse_when_off(request)
    reason = _off_reason(request.app)
    if reason is not None:
        raise HTTPException(status_code=403, detail=reason)


def _error(exc: BoothError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})


# ---------------------------------------------------------------- wiring


def _door_host(app: FastAPI) -> Any:
    """The pairing service the LAN door (and, through it, the internet door) answers for; a test rig
    may set its own host under the same key. None for a bare app with no state directory."""
    host = getattr(app.state, PAIRING_SERVICE_KEY, None)
    if host is None and getattr(app.state, "state_db_path", None) is not None:
        host = b2b_pairing.service_for(app)
    return host


def booth_for(app: FastAPI) -> booth.Booth:
    """The engine's one booth, attached to the pairing door so the partner's lanes reach it."""
    with _LOCK:
        value = getattr(app.state, _BOOTH_KEY, None)
        if not isinstance(value, booth.Booth):
            value = booth.Booth()
            setattr(app.state, _BOOTH_KEY, value)
            b2b_booth_transfer_hook.attach(app, value)  # B2BBOOTH-40: committed loads reach the track transfer
            value.on_invite(lambda side, audio_laptop: accept_invite(app, side, audio_laptop))  # B2BBOOTH-121
    host = _door_host(app)
    if host is not None:
        host.booth = value
    return value


def _lane_clients(app: FastAPI) -> dict[str, httpx.Client]:
    """One kept-alive client per lane: the door is HTTP/1.1 keep-alive with Nagle off, so a POST pays
    no handshake, and a control never queues behind an ops POST on the same connection."""
    with _LOCK:
        clients = getattr(app.state, _CLIENTS_KEY, None)
        if clients is None:
            limits = httpx.Limits(max_keepalive_connections=1, keepalive_expiry=25.0)
            clients = {lane: httpx.Client(limits=limits) for lane in ("ops", "ctl")}
            setattr(app.state, _CLIENTS_KEY, clients)
        return clients


def _peer_request(app: FastAPI) -> Request:
    return Request({"type": "http", "app": app, "method": "GET", "path": "/", "headers": []})


def _answer(status: int, body: Any, where: str) -> dict[str, Any]:
    if status != 200 or not isinstance(body, dict):
        raise BoothError("peer_refused", f"{where} answered {status}: {str(body)[:300]}", 502)
    return body


def _datagram_channel(url: str, token: str | None, side: booth.Side) -> DatagramSocket | None:
    """B2BBOOTH-97: the sealed UDP channel to the LAN partner, or None without a pairing token to key it.
    B2BBOOTH-110: its host comes from ``lan_host_for_media`` (409 ``needs_lan_path`` for the relay, a
    named 500 ``bad_peer_url`` for a URL with no host), never parsed here."""
    host = lan_host_for_media(url)
    if not token:
        return None
    try:
        return DatagramSocket(token, side, host, bind_host="::" if ":" in host else "0.0.0.0")
    except (OSError, DatagramError):
        return None  # no UDP socket here: the door CTL lane carries everything (GET /booth says why)


def wire_transport(app: FastAPI, target: booth.Booth, side: booth.Side = "inviter") -> str | None:
    """Point the booth at the partner: the LAN door when a peer URL is set (plus the sealed datagram
    lane, B2BBOOTH-97), else the internet relay door when paired over it. Returns the transport's name,
    or None with no partner to reach."""
    url, token, source = _peer_config(_peer_request(app))
    if url is not None:
        clients = _lane_clients(app)
        headers = {"Authorization": f"Bearer {token}"} if token else {}

        def lan_post(lane: Lane, envelope: dict[str, Any], timeout: float) -> dict[str, Any]:
            response = clients[lane].post(
                f"{url}{BOOTH_DOOR_PREFIX}{lane}", json=envelope, headers=headers, timeout=timeout
            )
            return _answer(response.status_code, response.json(), f"peer {url}")

        def lan_invite(body: dict[str, Any], timeout: float) -> dict[str, Any]:
            response = httpx.post(f"{url}{BOOTH_DOOR_PREFIX}{INVITE_PATH}", json=body, headers=headers, timeout=timeout)
            return _answer(response.status_code, response.json(), f"peer {url}")

        target.attach_transport(lan_post, f"lan:{source}", invite=lan_invite)
        target.attach_datagram(_datagram_channel(url, token, side))
        return f"lan:{source}"
    internet = getattr(app.state, _INTERNET_KEY, None)
    if internet is not None and getattr(internet, "pairing", None) is not None:

        def relay_post(lane: Lane, envelope: dict[str, Any], timeout: float) -> dict[str, Any]:
            answer = internet.door("POST", f"{BOOTH_DOOR_PREFIX}{lane}", "", envelope, timeout)
            return _answer(answer["status"], answer["body"], "the partner over the internet relay")

        def relay_invite(body: dict[str, Any], timeout: float) -> dict[str, Any]:
            answer = internet.door("POST", f"{BOOTH_DOOR_PREFIX}{INVITE_PATH}", "", body, timeout)
            return _answer(answer["status"], answer["body"], "the partner over the internet relay")

        # The relay door's floor is tens of ms with seconds-long spikes (rig, Wed 14 Oct 2026): wait
        # longer before calling a POST failed than on the LAN.
        target.attach_transport(relay_post, "internet", timeout_scale=INTERNET_TIMEOUT_SCALE, invite=relay_invite)
        target.attach_datagram(None)  # known gap: an internet pairing keeps the door CTL lane
        return "internet"
    target.attach_transport(None)
    target.attach_datagram(None)
    return None


def shutdown(app: FastAPI) -> None:
    value = getattr(app.state, _BOOTH_KEY, None)
    if isinstance(value, booth.Booth):
        value.shutdown()
    b2b_booth_transfer_hook.detach(app)
    for client in (getattr(app.state, _CLIENTS_KEY, None) or {}).values():
        client.close()


def _pairing_role(request: Request) -> booth.Side | None:
    return pairing_role(request.app)


def pairing_role(app: FastAPI) -> booth.Side | None:
    """This laptop's pairing role (LAN, else internet), or None without a pairing."""
    host = _door_host(app)
    role = host.status().get("role") if host is not None else None
    internet = getattr(app.state, _INTERNET_KEY, None)
    if role is None and internet is not None and getattr(internet, "pairing", None) is not None:
        role = internet.pairing.role
    return role if role in ("inviter", "joiner") else None


def _is_open(view: dict[str, Any]) -> bool:
    return view["side"] is not None and view["state"] != "off" and not view["ended"]


def open_side(app: FastAPI, side: booth.Side, audio_laptop: booth.Side) -> dict[str, Any]:
    """B2BBOOTH-121: open ``side`` on this engine (kept when already open on that side) and, as the
    inviter (the only side that commits), name the audio laptop. Raises BoothError, never guesses."""
    role = pairing_role(app)
    if role is not None and role != side:
        raise BoothError(
            "role_mismatch", f"this laptop paired as the {role}, so it cannot open the booth as the {side}", 409
        )
    target = booth_for(app)
    if not (_is_open(target.view(enabled=True)) and target.side == side):
        if wire_transport(app, target, side) is None:
            raise BoothError("no_peer", "no paired partner to reach: pair first (LAN or internet)", 409)
        target.open(side)
    view = target.view(enabled=True)
    if side == "inviter" and view["settings"]["audio_laptop"] != audio_laptop:
        target.settings({"audio_laptop": audio_laptop})
    return target.view(enabled=True)


def accept_invite(app: FastAPI, side: booth.Side, audio_laptop: booth.Side) -> dict[str, Any]:
    """The partner pressed Start (door ``POST /b2b-booth/invite``): open the other side here."""
    reason = _off_reason(app)
    if reason is not None:
        raise BoothError(reason["code"], reason["message"], 403)
    return open_side(app, side, audio_laptop)


def start_on_boot(app: FastAPI) -> None:
    """B2BBOOTH-121: with the flag on, build the booth at boot so the pairing door can carry a partner's
    invite before this laptop's page has asked for the booth. Flag off: nothing is built (B2BBOOTH-114)."""
    if getattr(app.state, "feature_flags", None) is not None and _off_reason(app) is None:
        booth_for(app)
        # B2BBOOTH-16134: a completed pairing opens the booth on both laptops.
        b2b_pairing.on_paired(app, start_after_pairing)


# ---------------------------------------------------------------- routes


@router.get("")
def api_booth(request: Request) -> dict[str, Any]:
    """The booth: state, epoch, this laptop's side and role (audio | control), seq, settings, every
    unit's holder / pending grab / turn lock / lease, the decks, counters, lanes and partner clock."""
    _refuse(request)
    return b2b_booth_transfer_hook.annotate_decks(request, booth_for(request.app).view(enabled=True))  # B2BBOOTH-45


def start_booth(app: FastAPI, choice: Literal["this", "partner", "inviter"]) -> tuple[booth.Booth, Any]:
    """B2BBOOTH-121: open this laptop's side and invite the partner to open the other. ``choice`` names
    the audio laptop: this one, the partner's, or the inviter's (whichever side that is). Raises
    BoothError with the reason, never guesses."""
    side = pairing_role(app)
    if side is None:
        raise BoothError("not_paired", "no pairing on this laptop: pair with B2B Link first", 409)
    if choice == "this":
        audio_laptop: booth.Side = side
    elif choice == "partner":
        audio_laptop = other_side(side)
    elif choice == "inviter":
        audio_laptop = "inviter"
    target = booth_for(app)
    if _is_open(target.view(enabled=True)):
        raise BoothError("already_open", "the shared booth is already open: leave it first", 409)
    # The partner opens first, so a partner that cannot open leaves nothing half-open here. When this
    # laptop is the inviter, the partner's joiner re-asks every REASK_S until this side opens (ms later).
    if wire_transport(app, target, side) is None:
        raise BoothError("no_peer", "no paired partner to reach: pair first (LAN or internet)", 409)
    partner = target.invite_partner(side, audio_laptop)
    open_side(app, side, audio_laptop)
    return target, partner


def start_after_pairing(app: FastAPI) -> dict[str, Any]:
    """B2BBOOTH-16134 (the maintainer, Wed 18 Nov 2026: two linked sessions share four decks): a completed
    pairing opens the shared booth on both laptops at once, the inviter's laptop feeding the room.
    A booth already open stays as it is. The answer says what happened; a failure is reported, never
    swallowed, and the pairing itself stands."""
    if _off_reason(app) is not None:
        return {
            "started": False,
            "code": "flag_off",
            "message": "b2b.shared_booth is off: the pairing does not open the booth",
        }
    try:
        start_booth(app, "inviter")
    except BoothError as exc:
        if exc.code != "already_open":
            _log.warning("pairing done but the shared booth did not open: %s (%s)", exc, exc.code)
        return {"started": False, "code": exc.code, "message": str(exc)}
    return {"started": True, "code": None, "message": None}


@router.post("/start")
def api_booth_start(request: Request, body: StartIn | None = None) -> dict[str, Any]:
    """B2BBOOTH-121, the front door: open this laptop's side and invite the partner to open the other,
    the audio laptop being this one (default) or the partner's. One call, either laptop."""
    _refuse(request)
    try:
        target, partner = start_booth(request.app, body.audio_laptop if body is not None else "this")
    except BoothError as exc:
        raise _error(exc) from exc
    view = b2b_booth_transfer_hook.annotate_decks(request, target.view(enabled=True))
    return {**view, "partner": partner}


@router.post("/open")
def api_booth_open(request: Request, body: OpenIn | None = None) -> dict[str, Any]:
    """Open the booth as the inviter (a new epoch) or join it; ``side`` defaults to the pairing role."""
    _refuse(request)
    side = body.side if body is not None and body.side is not None else _pairing_role(request)
    if side is None:
        raise HTTPException(
            status_code=409,
            detail={"code": "not_paired", "message": "no pairing role on this laptop: pair first, or pass side"},
        )
    target = booth_for(request.app)
    wire_transport(request.app, target, side)
    try:
        return target.open(side)
    except BoothError as exc:
        raise _error(exc) from exc


@router.delete("")
def api_booth_close(request: Request) -> dict[str, Any]:
    """End the booth (``end`` reaches the partner through the log) and close it on this laptop."""
    _refuse(request)
    try:
        closed = booth_for(request.app).close()
    except BoothError as exc:
        raise _error(exc) from exc
    b2b_booth_transfer_hook.close(request, "booth closed")  # B2BBOOTH-46: delete booth-received files now
    return closed


async def _json_body(request: Request, limit: int) -> Any:
    """The body is read after the flag check, so a disabled booth answers 403 with its reason, never 422."""
    raw = await request.body()
    if len(raw) > limit:
        raise HTTPException(status_code=413, detail={"code": "too_large", "message": f"at most {limit} bytes"})
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "bad_json", "message": str(exc)[:300]}) from exc


@router.post(
    "/intent",
    openapi_extra={"requestBody": {"content": {"application/json": {"schema": {"type": "object"}}}, "required": True}},
)
async def api_booth_intent(request: Request) -> dict[str, Any]:
    """One intent: ``{kind: "op", op, t_page_us?}`` (load, play, pause, cue, seek, hotcue, loop,
    loop_off, grab, yield, refuse, release, onair, setting, end) or ``{kind: "control", unit, ctl,
    value, t_page_us?}``. 409 carries the engine's refusal reason (``not_holder``, ``too_late``...)."""
    _refuse(request)
    body = await _json_body(request, MAX_INTENT_BYTES)
    try:
        return booth_for(request.app).intent(body)
    except BoothError as exc:
        raise _error(exc) from exc


@router.put("/settings")
def api_booth_settings(request: Request, body: SettingsIn) -> dict[str, Any]:
    """This DJ's ``lock_half_on_turn``, ``audio_laptop``, ``two_outputs``: a ``setting`` op through the log."""
    _refuse(request)
    try:
        return booth_for(request.app).settings(body.model_dump())
    except BoothError as exc:
        raise _error(exc) from exc


@router.post(
    "/position",
    openapi_extra={"requestBody": {"content": {"application/json": {"schema": {"type": "object"}}}, "required": True}},
)
async def api_booth_position(request: Request) -> dict[str, Any]:
    """The audio laptop page's sample ``{deck, pos_frames, at_link_us, rate}``, relayed newest-wins."""
    _refuse(request)
    body = await _json_body(request, 4096)
    try:
        return booth_for(request.app).position(body)
    except BoothError as exc:
        raise _error(exc) from exc


@router.get("/log")
def api_booth_log(request: Request, since: int = Query(0, ge=0)) -> dict[str, Any]:
    """The committed log of this epoch after ``since`` (agents; the page gets it in its snapshot)."""
    _refuse(request)
    return booth_for(request.app).log_since(since)


def _quality_ring(app: FastAPI) -> QualityRing:
    with _LOCK:
        ring = getattr(app.state, _QUALITY_KEY, None)
        if not isinstance(ring, QualityRing):
            ring = QualityRing()
            setattr(app.state, _QUALITY_KEY, ring)
        return ring


def _from_this_laptop(request: Request) -> bool:
    host = request.client.host if request.client is not None else ""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@router.post(
    "/quality",
    openapi_extra={"requestBody": {"content": {"application/json": {"schema": {"type": "object"}}}, "required": True}},
)
async def api_booth_quality_post(request: Request) -> dict[str, Any]:
    """B2BBOOTH-98: this laptop's page (``?booth_quality=1``) posts its S4 tap ``drain()``; page only
    (a loopback client), bounded ring (the oldest posts are evicted, and the GET says how many)."""
    _refuse(request)
    if not _from_this_laptop(request):
        raise HTTPException(
            status_code=403,
            detail={"code": "not_this_laptop", "message": "only this laptop's own page posts its quality tap"},
        )
    raw = await request.body()
    if len(raw) > MAX_POST_BYTES:
        raise HTTPException(status_code=413, detail={"code": "too_large", "message": f"at most {MAX_POST_BYTES} bytes"})
    try:
        drain = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "bad_json", "message": str(exc)[:300]}) from exc
    try:
        return {"accepted": True, "ring": _quality_ring(request.app).post(drain, len(raw))}
    except BoothError as exc:
        raise _error(exc) from exc


@router.get("/quality")
def api_booth_quality(request: Request) -> dict[str, Any]:
    """B2BBOOTH-98: the kept tap drains merged into one (``taps``, ``inputs``, ``shown``, ``pings``,
    ``cue_tap``) plus ``ring`` (posts kept, bytes, evicted): what the real-Mac report reads."""
    _refuse(request)
    return _quality_ring(request.app).merged()


@router.delete("/quality")
def api_booth_quality_clear(request: Request) -> dict[str, Any]:
    """B2BBOOTH-98: empty the ring before a measured run."""
    _refuse(request)
    return {"cleared": True, "ring": _quality_ring(request.app).clear()}


def _socket_answer(target: booth.Booth, frame: Any) -> dict[str, Any]:
    """One intent or position sample sent up the page's own stream socket: the same handlers as
    ``POST /intent`` and ``POST /position``, answered on the socket with the frame's ``id``."""
    if not isinstance(frame, dict) or not isinstance(frame.get("id"), int) or len(frame) != 2:
        return {
            "type": "answer",
            "id": None,
            "refused": "bad_frame",
            "message": "a frame is {id, intent} or {id, position}",
        }
    answer: dict[str, Any] = {"type": "answer", "id": frame["id"]}
    handlers = {"intent": target.intent, "position": target.position}
    kind = next((k for k in frame if k != "id"), None)
    if kind not in handlers:
        return {**answer, "refused": "bad_frame", "message": "a frame is {id, intent} or {id, position}"}
    try:
        result = handlers[kind](frame[kind])
    except BoothError as exc:
        return {**answer, "refused": exc.code, "status": exc.status, "message": str(exc)}
    return {**answer, **result, "refused": None}


@router.websocket("/stream")
async def api_booth_stream(websocket: WebSocket) -> None:
    """The page's stream (one per page). Down: the snapshot first, then each event in the engine's order.
    Up: the page's intents and position samples as ``{id, intent}`` / ``{id, position}`` frames, each
    answered ``{type: answer, id, refused, ...}`` after the events it caused (the same handlers as
    ``POST /intent`` and ``/position``; one kept socket spares the page a request per knob move)."""
    app = websocket.app
    if _off_reason(app) is not None:
        await websocket.close()  # before accept: the handshake is refused with HTTP 403
        return
    await websocket.accept()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=STREAM_QUEUE)

    def put(event: dict[str, Any] | None) -> None:
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            queue._queue.clear()  # type: ignore[attr-defined]  # the slow page resubscribes to a snapshot
            queue.put_nowait(None)

    async def send_events() -> None:
        while True:
            event = await queue.get()
            if event is None:
                await websocket.close(code=SLOW_CONSUMER_CODE, reason="slow consumer")
                return
            await websocket.send_text(json.dumps(event))

    target = booth_for(app)
    unsubscribe = target.subscribe(lambda event: loop.call_soon_threadsafe(put, event))
    sender = asyncio.ensure_future(send_events())
    try:
        while not sender.done():
            receiver = asyncio.ensure_future(websocket.receive_text())
            done, _ = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
            if receiver not in done:
                receiver.cancel()
                break
            try:
                frame = json.loads(receiver.result())
            except ValueError:
                frame = None
            # call_soon after the events the intent scheduled (call_soon_threadsafe), so the answer follows them.
            loop.call_soon(put, _socket_answer(target, frame))
    except WebSocketDisconnect:
        return
    finally:
        unsubscribe()
        sender.cancel()
