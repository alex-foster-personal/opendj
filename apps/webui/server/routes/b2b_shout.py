"""LINK-29..LINK-31: B2B shout bubbles over the existing peer channel (pull only).

- ``POST /api/v1/b2b/shout`` ``{preset_id, stable_id?}``: send a preset. A preset that
  attaches a track ("I think this next...") takes ``stable_id`` or, without it, the
  page's selected browser row, else the first loaded deck that is not playing.
- ``POST /api/v1/b2b/shout/{id}/reply`` ``{reply: up|wait|down|dismiss}``: answer an
  incoming shout. ``POST /api/v1/b2b/shout/{id}/ack`` closes an answered outgoing one.
- ``GET /api/v1/b2b/shouts``: the feed (presets, last 10 each way, peer status). Each
  call pulls the peer's outbox server-side from the same peer URL + token as the PEER
  row, so the page still only talks to its own engine.
- ``GET /api/v1/b2b/shouts/outbox?since=<seq>``: this engine's own events; this is
  what the OTHER engine pulls (the token-guarded listener forwards it).

The attached track is metadata only for now (title, artist, key, BPM). A LISTEN
button that pre-listens it on the CUE bus is a follow-up PR, not shipped here.

Every route is 403 while ``link.tempo_sync`` is off. The outbox lives in memory: an
engine restart starts a new epoch and the other side drops its cache.
"""

from __future__ import annotations

import json
import math
import threading
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from apps.b2b_session.b2b_shout import (
    FREE_TEXT_ID,
    PeerCache,
    ShoutOutbox,
    ShoutRateLimited,
    build_feed,
    preset_by_id,
)
from apps.b2b_session.peer_now_playing import key_notations

from ..backend import StateBackend
from ..deps import get_read_state
from .b2b_peer import _fail, _machine_label, channel_kind, peer_channel
from .b2b_peer import _peer_get as peer_get_any
from .link_tempo import _refuse_when_off

router = APIRouter(prefix="/b2b", tags=["link"])
MOUNT_UNDER_API_PREFIX = True

PEER_TIMEOUT_S = 1.5
_OUTBOX_KEY = "b2b_shout_outbox"
_PEER_CACHE_KEY = "b2b_shout_peer_cache"
_INIT_LOCK = threading.Lock()


class ShoutIn(BaseModel):
    preset_id: str
    stable_id: str | None = None
    #: TEMPORARY free-text shout (preset_id "free_text"), up to 80 characters.
    text: str | None = None


class ReplyIn(BaseModel):
    reply: str


# ---------------------------------------------------------------- state


def _outbox(request: Request) -> ShoutOutbox:
    with _INIT_LOCK:
        box = getattr(request.app.state, _OUTBOX_KEY, None)
        if not isinstance(box, ShoutOutbox):
            box = ShoutOutbox(machine=_machine_label(request.app.state))
            setattr(request.app.state, _OUTBOX_KEY, box)
        return box


def _peer_cache(request: Request) -> PeerCache:
    with _INIT_LOCK:
        cache = getattr(request.app.state, _PEER_CACHE_KEY, None)
        if not isinstance(cache, PeerCache):
            cache = PeerCache()
            setattr(request.app.state, _PEER_CACHE_KEY, cache)
        return cache


def _peer_get(request: Request, path: str, timeout_s: float) -> tuple[str, httpx.Response]:
    """GET ``path`` on the partner over its paired channel; fails closed with the PEER row's codes."""
    url, response, _rtt = peer_get_any(request, path, timeout_s)
    if response.status_code != 200:
        raise _fail(502, "peer_error", f"Peer {url} answered {response.status_code}: {response.text[:300]}")
    return url, response


def _pull_peer(request: Request) -> dict[str, Any]:
    """Fold the peer's new outbox events into the cache; returns the peer status block."""
    channel, _source = peer_channel(request.app)
    url = None if channel is None else channel.label
    cache = _peer_cache(request)
    try:
        _where, response = _peer_get(request, f"/api/v1/b2b/shouts/outbox?since={cache.seq}", PEER_TIMEOUT_S)
        try:
            cache.absorb(response.json())
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            raise _fail(502, "peer_error", f"Peer {url} sent a bad outbox page: {exc}") from exc
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"code": "peer_error", "message": str(exc.detail)}
        return {
            "url": url,
            "reachable": False,
            "code": detail["code"],
            "message": detail["message"],
            "channel": channel_kind(url),
        }
    return {"url": url, "reachable": True, "code": None, "message": None, "channel": channel_kind(url)}


# ---------------------------------------------------------------- track attach


def _attach_source(request: Request, stable_id: str | None) -> tuple[str, str]:
    """``(stable_id, source)``: explicit, else the selected browser row, else a cued deck."""
    if stable_id:
        return stable_id, "explicit"
    mirror = getattr(request.app.state, "ui_mirror", None)
    if not isinstance(mirror, dict):
        raise _fail(409, "no_track", "No stable_id given and no performance page is open to read a selection from")
    selected = (mirror.get("browser") or {}).get("selected_row")
    if isinstance(selected, str) and selected:
        return selected, "selected"
    decks_raw = mirror.get("decks")
    decks: dict[str, Any] = decks_raw if isinstance(decks_raw, dict) else {}
    for deck_id, deck in sorted(decks.items()):
        if (
            isinstance(deck, dict)
            and isinstance(deck.get("stable_id"), str)
            and deck["stable_id"]
            and deck.get("playing") is not True
        ):
            return deck["stable_id"], f"deck {deck_id}"
    raise _fail(409, "no_track", "Select a track in the browser or cue one on a stopped deck first")


def _track_card(backend: StateBackend, stable_id: str, source: str) -> dict[str, Any]:
    track = backend.get_track(stable_id)  # NotFoundError -> 404 via the app's handler
    camelot, musical = key_notations(track.key)
    return {
        "stable_id": track.stable_id,
        "title": track.title,
        "artist": track.artist,
        "key": track.key,
        "key_camelot": camelot,
        "key_musical": musical,
        "bpm": track.bpm,
        "source": source,
    }


# ---------------------------------------------------------------- routes


@router.get("/shouts")
def api_b2b_shouts(request: Request) -> dict[str, Any]:
    """The bubble feed: presets, last 10 shouts each way with answers, and the peer status."""
    _refuse_when_off(request)
    peer = _pull_peer(request)
    return {**build_feed(_outbox(request), _peer_cache(request)), "peer": peer}


@router.get("/shouts/outbox")
def api_b2b_shouts_outbox(request: Request, since: int = Query(0, ge=0)) -> dict[str, Any]:
    """This engine's own shouts and replies after ``since`` (what the other engine pulls)."""
    _refuse_when_off(request)
    return _outbox(request).since(since)


def _send_shout(request: Request, preset_id: str, track: dict[str, Any] | None, text: str | None) -> dict[str, Any]:
    """LINKSHOUT-01: a flood is 429 with Retry-After, so a client knows when to send again."""
    try:
        return _outbox(request).shout(preset_id, track, text)
    except ShoutRateLimited as exc:
        raise HTTPException(
            status_code=429,
            detail={"code": "shout_rate_limited", "message": str(exc), "retry_after_s": round(exc.retry_after_s, 3)},
            headers={"Retry-After": str(max(1, math.ceil(exc.retry_after_s)))},
        ) from exc


@router.post("/shout")
def api_b2b_shout(
    request: Request,
    body: ShoutIn,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008  # FastAPI DI
) -> dict[str, Any]:
    """Send a preset shout. It reaches the peer on its next poll of this outbox."""
    _refuse_when_off(request)
    if body.preset_id == FREE_TEXT_ID or body.text is not None:
        if body.stable_id:
            raise HTTPException(status_code=422, detail="a free-text shout does not carry a track")
        try:
            return _send_shout(request, body.preset_id, None, body.text)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        _pid, _text, attaches = preset_by_id(body.preset_id)
    except KeyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    track = _track_card(backend, *_attach_source(request, body.stable_id)) if attaches else None
    if not attaches and body.stable_id:
        raise HTTPException(status_code=422, detail=f"preset {body.preset_id!r} does not carry a track")
    return _send_shout(request, body.preset_id, track, None)


@router.post("/shout/{shout_id}/reply")
def api_b2b_shout_reply(request: Request, shout_id: str, body: ReplyIn) -> dict[str, Any]:
    """Answer (or dismiss) an INCOMING shout; the sender reads it from this outbox."""
    _refuse_when_off(request)
    _machine, peer_events = _peer_cache(request).snapshot()
    if not any(e.get("kind") == "shout" and e.get("id") == shout_id for e in peer_events):
        raise _fail(404, "unknown_shout", f"No incoming shout {shout_id!r} from the peer")
    try:
        return _outbox(request).reply(shout_id, body.reply)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/shout/{shout_id}/ack")
def api_b2b_shout_ack(request: Request, shout_id: str) -> dict[str, Any]:
    """Close the bubble of one of THIS side's own shouts (local only, never sent)."""
    _refuse_when_off(request)
    box = _outbox(request)
    if box.own_shout(shout_id) is None:
        raise _fail(404, "unknown_shout", f"No outgoing shout {shout_id!r} on this machine")
    box.ack(shout_id)
    return {"id": shout_id, "open": False}
