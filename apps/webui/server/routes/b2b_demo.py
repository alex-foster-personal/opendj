"""B2BDEMO-01..05: start and stop the B2B demo partner (apps/b2b_session/b2b_demo.py).

- ``POST /api/v1/b2b/demo`` ``{action: "start" | "stop", speed?, start_at_s?}``
- ``GET /api/v1/b2b/demo``: where the script is, what is next, the demo's own events.

Start saves this engine's peer config, shout peer cache, Link role and Link join (with the
Carabiner port it was joined on), then points them at the demo: peer config ``source:
"demo"`` (the demo's loopback door), a fresh shout peer cache, role FOLLOWING (the demo DJ
starts ON AIR), and Link re-joined on the demo's virtual Link port, which JOIN keeps dialing
while the demo runs. Stop puts every saved value back exactly; a Carabiner that will not
answer any more is named in ``restore_error``, never papered over.

Start is refused (409 ``live_session``) while Link is joined to a real Carabiner with a
peer, so a demo can never take over a live set; the refusal names what is active
(``detail.active``: Link peers, the paired partner, a B2B session with it). ``leave_active:
true`` is the "Leave and start demo" answer to that refusal: the demo's own save and restore
disconnect the Link join and the paired peer (never forgetting the pairing) and Exit puts them
back; the status names what was left in ``left_active``. Every route is 403 while
``link.tempo_sync`` is off. Nothing starts a demo but this route (and its CLI/MCP twins).
"""

from __future__ import annotations

import itertools
import threading
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from apps.ableton_link import CarabinerClient, CarabinerUnavailable
from apps.b2b_session.b2b_demo import DEMO_MACHINE, MAX_SPEED, MIN_SPEED, DemoSession, DemoTrack
from apps.b2b_session.b2b_shout import PeerCache
from apps.b2b_sync.http import RoleAuthority

from ..backend import StateBackend, TrackFilter
from ..deps import get_read_state
from . import b2b_shout
from .b2b_peer import _PEER_KEY, _content_hash, _fail, _load_overview
from .link_tempo import _ROLE_KEY, _STATE_KEY, LINK_PORT_OVERRIDE_KEY, _client, _refuse_when_off, new_link_client

router = APIRouter(prefix="/b2b", tags=["link"])
MOUNT_UNDER_API_PREFIX = True

_DEMO_KEY = "b2b_demo_session"
_SAVED_KEY = "b2b_demo_saved"
_LOCK = threading.Lock()
_ABSENT = "absent"
#: Tracks shorter than this make a poor demo; shorter than the script, a deck loops.
MIN_TRACK_S = 30.0
TRACK_SCAN_LIMIT = 500


class DemoIn(BaseModel):
    action: Literal["start", "stop"]
    #: Script speed (tests and screenshots run it faster); 1 is real time.
    speed: float = Field(default=1.0, ge=MIN_SPEED, le=MAX_SPEED)
    #: Start part-way into the script (seconds), e.g. 85 to see the drop soon.
    start_at_s: float = Field(default=0.0, ge=0.0)
    #: B2BDEMO-06: start even with a live Link session or B2B partner; the demo disconnects them
    #: and Exit restores them. Without it, a live session is refused 409 ``live_session``.
    leave_active: bool = False


# ---------------------------------------------------------------- helpers


def _session(request: Request) -> DemoSession | None:
    session = getattr(request.app.state, _DEMO_KEY, None)
    return session if isinstance(session, DemoSession) else None


def _inactive() -> dict[str, Any]:
    return {"active": False, "machine": DEMO_MACHINE, "link": None}


def _pick_tracks(request: Request, backend: StateBackend) -> tuple[DemoTrack, DemoTrack]:
    """Two library tracks with a BPM and a full length, closest in tempo (a plausible mix).
    Read-only: metadata and the overview the deck strip would draw."""
    page = backend.list_tracks(TrackFilter(limit=TRACK_SCAN_LIMIT))
    usable = sorted(
        (t for t in page.items if t.bpm and t.bpm > 0 and t.title and (t.duration_ms or 0) / 1000.0 >= MIN_TRACK_S),
        key=lambda t: float(t.bpm),
    )
    if len(usable) < 2:
        raise _fail(
            409,
            "no_tracks",
            f"The demo needs 2 library tracks with a BPM and {MIN_TRACK_S:g}+ s long; found {len(usable)}",
        )
    pair = min(itertools.pairwise(usable), key=lambda ab: abs(float(ab[0].bpm) - float(ab[1].bpm)))
    return _demo_track(request, pair[0], backend), _demo_track(request, pair[1], backend)


def _demo_track(request: Request, track: Any, backend: StateBackend) -> DemoTrack:
    overview: dict[str, Any] | None = None
    error: str | None = None
    try:
        overview = _load_overview(request, track.stable_id, backend)
    except HTTPException as exc:
        error = f"no overview: {exc.detail}"
    except (ValueError, KeyError) as exc:
        error = f"no overview: {exc}"
    return DemoTrack(
        stable_id=track.stable_id,
        title=track.title,
        artist=track.artist,
        key=track.key,
        bpm=float(track.bpm),
        duration_s=float(track.duration_ms) / 1000.0,
        content_hash=_content_hash(request, track.stable_id),
        overview=overview,
        overview_error=error,
    )


def active_things(request: Request) -> dict[str, Any]:
    """B2BDEMO-06: what a demo would disconnect: the Link join (and its peers), the paired partner,
    and a B2B session with it (Link joined while the peer config is the pairing)."""
    client = _client(request)
    snap = client.snapshot() if client is not None else None
    link_joined = snap is not None and snap.connected
    pairing = getattr(request.app.state, "b2b_pairing_service", None)
    record = getattr(pairing, "record", None)
    paired_with = getattr(record, "peer_label", None)
    peer = getattr(request.app.state, _PEER_KEY, None)
    in_session = link_joined and isinstance(peer, dict) and peer.get("source") == "paired"
    return {
        "link_joined": link_joined,
        "link_peers": (snap.peers or 0) if snap is not None and snap.connected else 0,
        "paired_with": paired_with,
        "session_with": paired_with if in_session else None,
    }


def _refuse_live_session(request: Request) -> None:
    client = _client(request)
    if client is None or getattr(request.app.state, LINK_PORT_OVERRIDE_KEY, None) is not None:
        return
    snap = client.snapshot()
    if snap.connected and (snap.peers or 0) > 0:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "live_session",
                "message": f"Link is joined with {snap.peers} real peer(s) on {client.address}; leave the session before a demo",
                "active": active_things(request),
            },
        )


def _join(request: Request, port: int) -> CarabinerClient:
    client = new_link_client(port)
    client.start()
    setattr(request.app.state, _STATE_KEY, client)
    return client


def _swap_state(request: Request, key: str, value: Any) -> Any:
    """Set ``app.state.<key>`` (``_ABSENT`` deletes it) and return what was there."""
    previous = getattr(request.app.state, key, _ABSENT)
    if value is _ABSENT:
        if hasattr(request.app.state, key):
            delattr(request.app.state, key)
    else:
        setattr(request.app.state, key, value)
    return previous


# ---------------------------------------------------------------- start / stop


def _start(request: Request, body: DemoIn, backend: StateBackend) -> dict[str, Any]:
    left = active_things(request)
    if not body.leave_active:
        _refuse_live_session(request)
    session = DemoSession(
        tracks=_pick_tracks(request, backend),
        user_outbox=b2b_shout._outbox(request),
        speed=body.speed,
        start_at_s=body.start_at_s,
    )
    session.start()
    assert session.link is not None and session.door is not None
    current = _client(request)
    saved = {
        "link_port": None if current is None else current.port,
        _PEER_KEY: _swap_state(request, _PEER_KEY, {"url": session.door.url, "token": session.token, "source": "demo"}),
        b2b_shout._PEER_CACHE_KEY: _swap_state(request, b2b_shout._PEER_CACHE_KEY, PeerCache()),
        # LINKROLE-01: a fresh authority (FOLLOWING) for the demo; the real one comes back whole.
        _ROLE_KEY: _swap_state(request, _ROLE_KEY, RoleAuthority(uuid.uuid4().hex)),
    }
    setattr(request.app.state, _SAVED_KEY, saved)
    setattr(request.app.state, LINK_PORT_OVERRIDE_KEY, session.link.port)
    setattr(request.app.state, _DEMO_KEY, session)
    if current is not None:
        current.stop()
    try:
        _join(request, session.link.port)
    except CarabinerUnavailable as exc:
        _stop(request)
        raise _fail(503, "demo_link_failed", f"The demo's virtual Link did not answer: {exc}") from exc
    return {**session.status(), "left_active": left if body.leave_active else None}


def _stop(request: Request) -> dict[str, Any]:
    session = _session(request)
    saved = getattr(request.app.state, _SAVED_KEY, None)
    if session is None or not isinstance(saved, dict):
        return {**_inactive(), "restored": None, "restore_error": None}
    demo_client = _client(request)
    if demo_client is not None:
        demo_client.stop()
    setattr(request.app.state, _STATE_KEY, None)
    for key in (LINK_PORT_OVERRIDE_KEY, _DEMO_KEY, _SAVED_KEY):
        _swap_state(request, key, _ABSENT)
    session.stop()
    for key in (_PEER_KEY, b2b_shout._PEER_CACHE_KEY, _ROLE_KEY):
        _swap_state(request, key, saved[key])
    restore_error: str | None = None
    if saved["link_port"] is not None:
        try:
            _join(request, int(saved["link_port"]))
        except CarabinerUnavailable as exc:
            setattr(request.app.state, _STATE_KEY, None)
            restore_error = f"Link was joined on port {saved['link_port']} before the demo and could not re-join: {exc}"
    peer = saved[_PEER_KEY]
    restored = {
        "link_joined": saved["link_port"] is not None and restore_error is None,
        "link_port": saved["link_port"],
        "peer_source": peer.get("source") if isinstance(peer, dict) else ("env or unset" if peer == _ABSENT else None),
        "role": saved[_ROLE_KEY].role if isinstance(saved[_ROLE_KEY], RoleAuthority) else None,
    }
    return {**_inactive(), "restored": restored, "restore_error": restore_error}


# ---------------------------------------------------------------- routes


@router.get("/demo")
def api_b2b_demo_status(request: Request) -> dict[str, Any]:
    """Where the demo script is (or ``active: false``)."""
    _refuse_when_off(request)
    session = _session(request)
    return _inactive() if session is None else session.status()


@router.post("/demo")
def api_b2b_demo(
    request: Request,
    body: DemoIn,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008  # FastAPI DI
) -> dict[str, Any]:
    """Start (idempotent: a running demo answers its status) or stop the demo partner."""
    _refuse_when_off(request)
    with _LOCK:
        if body.action == "stop":
            return _stop(request)
        session = _session(request)
        if session is not None:
            return session.status()
        return _start(request, body, backend)


def shutdown(app: Any) -> None:
    """Engine shutdown: stop a running demo's threads and ports (state is discarded)."""
    session = getattr(app.state, _DEMO_KEY, None)
    if isinstance(session, DemoSession):
        session.stop()
