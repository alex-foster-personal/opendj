"""B2BCURSOR-01..B2BCURSOR-03: the other DJ's mouse cursor over the existing peer channel (pull only).

- ``POST /api/v1/b2b/cursor`` ``{anchor, fx, fy, vx, vy, visible}``: overwrite this engine's
  slot with the page's latest pointer position. 429 if sent faster than 25 Hz.
- ``GET /api/v1/b2b/cursor/latest``: this engine's own slot; this is what the OTHER
  engine pulls (the token-guarded listener forwards it).
- ``GET /api/v1/b2b/cursor/peer``: pulls the peer's slot server-side from the same peer
  URL + token as the PEER row, so the page still only talks to its own engine. A peer
  that is unset, down or refusing answers 200 with ``peer.reachable`` false and the code,
  exactly like the shout feed. A peer that answers an error status or a malformed page is a broken
  contract, not an absent peer: 502 ``peer_error``.

Every route is 403 while ``link.tempo_sync`` is off. Memory only: nothing is stored.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from apps.b2b_session.b2b_cursor import CursorRateLimited, CursorSlot, parse_peer_latest

from .b2b_peer import _fail, _machine_label, channel_kind, peer_channel
from .b2b_shout import _peer_get
from .link_tempo import _refuse_when_off

#: The flag gate is a router dependency so it runs BEFORE body validation: with Link off, even a
#: malformed POST is a 403, never a 422 that hints at a contract the caller may not use.
router = APIRouter(prefix="/b2b", tags=["link"], dependencies=[Depends(_refuse_when_off)])
MOUNT_UNDER_API_PREFIX = True

#: Short on purpose: the page polls at 10 Hz, so a slow peer must not stack requests.
PEER_TIMEOUT_S = 0.5
_SLOT_KEY = "b2b_cursor_slot"
#: The peer states the page shows as "not reachable" (200). Any other peer failure, such as a
#: 404 or 500 from the peer engine, is a broken contract and stays a 502 peer_error.
EXPECTED_PEER_STATES: frozenset[str] = frozenset({"no_peer_url", "peer_unreachable", "peer_refused"})
_INIT_LOCK = threading.Lock()


class CursorIn(BaseModel):
    #: Strict: a numeric string or a bool is not a fraction, every field is required, and an
    #: unknown field is a 422 (a drifted client must not get a silent success).
    model_config = ConfigDict(strict=True, extra="forbid")

    anchor: str
    fx: float
    fy: float
    vx: float
    vy: float
    visible: bool


def _slot(request: Request) -> CursorSlot:
    with _INIT_LOCK:
        slot = getattr(request.app.state, _SLOT_KEY, None)
        if not isinstance(slot, CursorSlot):
            slot = CursorSlot(machine=_machine_label(request.app.state))
            setattr(request.app.state, _SLOT_KEY, slot)
        return slot


@router.post("/cursor")
def api_b2b_cursor_post(request: Request, body: CursorIn) -> dict[str, Any]:
    """Overwrite this page's cursor; the peer sees it on its next pull."""
    try:
        fractions = {"fx": body.fx, "fy": body.fy, "vx": body.vx, "vy": body.vy}
        return _slot(request).post(body.anchor, fractions, body.visible)
    except CursorRateLimited as exc:
        raise HTTPException(
            status_code=429, detail={"code": "rate_limited", "message": str(exc)}, headers={"Retry-After": "1"}
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/cursor/latest")
def api_b2b_cursor_latest(request: Request) -> dict[str, Any]:
    """This engine's own latest cursor (what the other engine pulls)."""
    return _slot(request).latest()


@router.get("/cursor/peer")
def api_b2b_cursor_peer(request: Request) -> dict[str, Any]:
    """The other DJ's latest cursor, pulled now, with the round trip it cost."""
    channel, _source = peer_channel(request.app)
    url = None if channel is None else channel.label
    started = time.monotonic()
    try:
        _where, response = _peer_get(request, "/api/v1/b2b/cursor/latest", PEER_TIMEOUT_S)
    except HTTPException as exc:
        detail: dict[str, Any] = exc.detail if isinstance(exc.detail, dict) else {}
        if detail.get("code") not in EXPECTED_PEER_STATES:
            raise
        # Unset, down or refusing: an expected state, named in the answer.
        return {
            "peer": {
                "url": url,
                "reachable": False,
                "code": detail["code"],
                "message": detail["message"],
                "channel": channel_kind(url),
            },
            "machine": None,
            "cursor": None,
            "rtt_ms": None,
        }
    try:
        page = parse_peer_latest(response.json())
    except (json.JSONDecodeError, TypeError, ValueError, OverflowError) as exc:
        raise _fail(502, "peer_error", f"Peer {url} sent a bad cursor page: {exc}") from exc
    rtt_ms = round((time.monotonic() - started) * 1000.0)
    return {
        "peer": {"url": url, "reachable": True, "code": None, "message": None, "channel": channel_kind(url)},
        "machine": page["machine"],
        "epoch": page["epoch"],
        "seq": page["seq"],
        "cursor": page["cursor"],
        "rtt_ms": rtt_ms,
    }
