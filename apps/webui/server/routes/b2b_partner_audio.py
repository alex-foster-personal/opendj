"""B2BAUDIO-01..06: partner audio over HTTP (the pure half is ``apps.b2b_session.partner_audio``).

- ``GET  /api/v1/b2b/partner-audio``: intent (send, receive, gain) plus what the page applied
  (its ui-mirror ``partner_audio``: connected, latency, applied delay, packet loss).
- ``PUT  /api/v1/b2b/partner-audio {send?, receive?, gain?}``: change the intent; the page obeys
  within a poll. The LINK panel, ``opendj b2b_partner_audio`` and the MCP tools all write here.
- ``POST /api/v1/b2b/partner-audio/status``: B2BAUDIO-11, the page posts what it applied, once a
  second while it is paired (a hidden tab's ui-mirror is about a minute apart). ``GET`` serves the
  fresher of this and the mirror, with ``stale_ms`` and, when neither is fresh, ``applied_note``.
- ``POST /api/v1/b2b/partner-audio/signal``: the page posts one signalling message to this
  engine's outbox (validated; 422 with a named code otherwise).
- ``GET  /api/v1/b2b/partner-audio/outbox?since=N``: this engine's outbox. The ONLY route the
  partner reads, through the paired door (``peer_listener.ALLOWED``, bearer token).
- ``GET  /api/v1/b2b/partner-audio/inbox?since=N``: the PARTNER's outbox, fetched through its
  door with the pairing token, mDNS host candidates rewritten to the partner's LAN address.

Every route answers 403 while ``link.tempo_sync`` or ``b2b.partner_audio`` is off.
"""

from __future__ import annotations

import threading
from time import monotonic
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from apps.b2b_session import partner_audio

from . import b2b_peer
from .link_tempo import _refuse_when_off

router = APIRouter(prefix="/b2b/partner-audio", tags=["link"])
MOUNT_UNDER_API_PREFIX = True

PARTNER_AUDIO_FLAG_ID = "b2b.partner_audio"
OUTBOX_ROUTE = "/api/v1/b2b/partner-audio/outbox"
_OUTBOX_KEY = "b2b_partner_audio_outbox"
_INTENT_KEY = "b2b_partner_audio_intent"
_STATUS_KEY = "b2b_partner_audio_status"
#: A status body is a few hundred bytes of counters; anything near this is not one.
MAX_STATUS_BYTES = 8 * 1024
_LOCK = threading.Lock()
_DISABLED = {
    "code": "partner_audio_off",
    "message": "Partner audio is off in this build (feature flag b2b.partner_audio is off)",
}


class IntentIn(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    send: bool | None = None
    receive: bool | None = None
    gain: float | None = None


def _refuse(request: Request) -> None:
    _refuse_when_off(request)
    store = getattr(request.app.state, "feature_flags", None)
    if store is None or not store.enabled(PARTNER_AUDIO_FLAG_ID):
        raise HTTPException(status_code=403, detail=_DISABLED)


def _state(request: Request, key: str, factory: type[Any]) -> Any:
    with _LOCK:
        value = getattr(request.app.state, key, None)
        if not isinstance(value, factory):
            value = factory()
            setattr(request.app.state, key, value)
        return value


def outbox_for(request: Request) -> partner_audio.Outbox:
    return _state(request, _OUTBOX_KEY, partner_audio.Outbox)


def intent_for(request: Request) -> partner_audio.Intent:
    return _state(request, _INTENT_KEY, partner_audio.Intent)


def _published(request: Request) -> list[partner_audio.Published]:
    """What the page published, by both roads: its own status post and the ui-mirror."""
    out: list[partner_audio.Published] = []
    direct = getattr(request.app.state, _STATUS_KEY, None)
    if isinstance(direct, partner_audio.Published):
        out.append(direct)
    mirror = getattr(request.app.state, "ui_mirror", None)
    received = getattr(request.app.state, "ui_mirror_received_monotonic", None)
    if isinstance(mirror, dict) and isinstance(received, (int, float)):
        shaped = partner_audio.shape_applied(mirror.get("partner_audio"))
        if shaped is not None:
            hidden = partner_audio.page_hidden_of(mirror.get("partner_audio"))
            out.append(partner_audio.Published(shaped, float(received), "mirror", hidden))
    return out


def _status(request: Request) -> dict[str, Any]:
    url, _token, _source = b2b_peer._peer_config(request)
    view = partner_audio.applied_view(_published(request), monotonic(), b2b_peer.MAX_MIRROR_AGE_S)
    applied = view["applied"]
    receive = applied["receive"] if applied else None
    signal = applied.get("signal") if applied else None
    return {
        "intent": intent_for(request).as_dict(),
        "peer_configured": url is not None,
        # B2BAUDIO-11: `applied` with how old it is and which road it came by; when it is null,
        # `applied_note` says why and `last_applied` carries the stale status.
        **view,
        # The one-line answer an agent asks for: is the partner's audio playing here, how late
        # it arrives, and how far this laptop's own room output is delayed to match it.
        "receiving": None if receive is None else receive["connected"],
        # B2BAUDIO-22: whether partner audio is actually coming out: the share of the last seconds
        # of output that was real audio is at least half. ``receiving`` only says the stream is
        # connected; a connected stream that conceals everything is not playing. None: not measured.
        "playing": None
        if receive is None or receive["played_pct"] is None
        else receive["played_pct"] >= partner_audio.PLAYED_PCT_MIN,
        "played_pct": None if receive is None else receive["played_pct"],
        "latency_ms": None if receive is None else receive["latency_ms"],
        "applied_delay_ms": None if receive is None else receive["applied_delay_ms"],
        "packet_loss_pct": None if receive is None else receive["packet_loss_pct"],
        "level_peak_dbfs": None if receive is None else receive["level_peak_dbfs"],
        "waiting_on": None if receive is None else receive["waiting_on"],
        # B2BAUDIO-17: what the partner stream puts into THIS room after the fader, Speakers switch,
        # master volume and mute (-120: silence, so a muted receiver is provable), and how far apart
        # the two DJs land (stream latency less the applied room delay).
        "room_level_peak_dbfs": None if receive is None else receive["room_level_peak_dbfs"],
        "room_alignment_ms": None if receive is None else receive["room_alignment_ms"],
        # B2BAUDIO-14: concealed audio by cause: late for its play time, or never here in time.
        "packets_late": None if receive is None else receive["packets_late"],
        "packets_lost_network": None if receive is None else receive["packets_lost_network"],
        "packets_discarded": None if receive is None else receive["packets_discarded"],
        # B2BAUDIO-18: whether the partner's door answered the page's last signalling poll.
        "signal_ok": None if signal is None else signal["ok"],
    }


def _signal_error(exc: partner_audio.SignalError) -> HTTPException:
    return HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)})


@router.get("")
def api_partner_audio(request: Request) -> dict[str, Any]:
    """Send / receive intent, gain, and what the page applied (connected, latency, delay, loss)."""
    _refuse(request)
    return _status(request)


@router.put("")
def api_partner_audio_set(request: Request, body: IntentIn) -> dict[str, Any]:
    """Start or stop sending (serving this laptop's master to the partner), start or stop
    receiving (playing the partner's master into this laptop's room output), or set its gain."""
    _refuse(request)
    try:
        intent_for(request).update(body.send, body.receive, body.gain)
    except partner_audio.SignalError as exc:
        raise _signal_error(exc) from exc
    return _status(request)


@router.post("/status")
def api_partner_audio_status(request: Request, body: dict[str, Any]) -> dict[str, Any]:
    """B2BAUDIO-11: the page posts what it applied (the same object as its ui-mirror
    ``partner_audio``), on its own cadence, so a hidden tab's status stays current.

    A plain (threadpool) route: it runs once a second per page, and nothing here may hold the
    event loop that the stream's signalling and every other route share."""
    _refuse(request)
    declared = request.headers.get("content-length", "")
    if not declared.isdigit() or int(declared) > MAX_STATUS_BYTES:
        raise HTTPException(
            status_code=413,
            detail={
                "code": "too_large",
                "message": f"a status is at most {MAX_STATUS_BYTES} bytes with a Content-Length",
            },
        )
    shaped = partner_audio.shape_applied(body)
    if shaped is None:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "bad_status",
                "message": "a status needs send and receive, each with a state and connected",
            },
        )
    published = partner_audio.Published(shaped, monotonic(), "status", partner_audio.page_hidden_of(body))
    with _LOCK:
        setattr(request.app.state, _STATUS_KEY, published)
    return {"stored": True}


@router.post("/signal")
async def api_partner_audio_signal(request: Request) -> dict[str, Any]:
    _refuse(request)
    raw = await request.body()
    if len(raw) > partner_audio.MAX_SDP_BYTES + 1024:
        raise HTTPException(status_code=413, detail={"code": "too_large", "message": "signal body too large"})
    try:
        message = partner_audio.validate_signal(await request.json())
    except ValueError as exc:
        if isinstance(exc, partner_audio.SignalError):
            raise _signal_error(exc) from exc
        raise HTTPException(status_code=422, detail={"code": "bad_json", "message": str(exc)}) from exc
    return outbox_for(request).post(message)


@router.get("/outbox")
def api_partner_audio_outbox(request: Request, since: int = Query(0, ge=0)) -> dict[str, Any]:
    """This engine's signalling outbox; the partner reads it through the paired door."""
    _refuse(request)
    return outbox_for(request).since(since)


@router.get("/inbox")
def api_partner_audio_inbox(request: Request, since: int = Query(0, ge=0)) -> dict[str, Any]:
    """The partner's outbox through its door, mDNS host candidates rewritten to its LAN address."""
    _refuse(request)
    url, response, rtt_ms = b2b_peer._peer_get(request, f"{OUTBOX_ROUTE}?since={since}")
    if response.status_code != 200:
        raise HTTPException(
            status_code=502,
            detail={
                "code": "peer_error",
                "message": f"Peer {url} answered {response.status_code}: {response.text[:300]}",
            },
        )
    body = response.json()
    if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
        raise HTTPException(status_code=502, detail={"code": "peer_error", "message": f"Peer {url} sent no outbox"})
    host = b2b_peer.lan_host_for_media(url)
    body["messages"] = [partner_audio.rewrite_message(m, host) for m in body["messages"] if isinstance(m, dict)]
    body["peer_host"] = host
    body["door_rtt_ms"] = rtt_ms
    return body
