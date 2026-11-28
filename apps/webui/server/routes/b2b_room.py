"""B2BROOM-01..03: the Speakers switch and "who plays to the room", over HTTP.

``GET /api/v1/b2b/speakers`` / ``PUT /api/v1/b2b/speakers {"speakers_on": bool}``: this laptop's
switch (B2BROOM-01). The engine holds the choice (stored next to state.db); the performance
page polls it and zeroes only the room path, so the CLI, MCP and the LINK panel's button all
drive one value. ``applied`` is what the page last published in its ui-mirror ``room_output``
(``None`` while no page is open or the page predates the switch).

``DELETE /api/v1/b2b/speakers`` forgets the stored choice (B2BROOM-05): ``source`` goes back to
``unset`` and the laptop plays to its speakers again, as it does before anyone touched the switch.

``GET /api/v1/b2b/room``: the room verdict (B2BROOM-03) from this laptop's applied state and the
peer's ``room`` field (B2BROOM-02), fetched through the same peer proxy as the PEER row.

Neither is gated on ``link.tempo_sync``: Speakers off is useful without B2B, and with the flag off
the peer side reads as absent (a solo laptop).
"""

from __future__ import annotations

from pathlib import Path
from time import monotonic
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from apps.b2b_session import room_output

from . import b2b_peer

router = APIRouter(prefix="/b2b", tags=["link"])
MOUNT_UNDER_API_PREFIX = True


class SpeakersIn(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    speakers_on: bool


def _speakers_path(request: Request) -> Path:
    db = getattr(request.app.state, "state_db_path", None)
    if db is None:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "no_state_dir",
                "message": "This engine has no state directory, so the Speakers switch cannot be stored",
            },
        )
    return Path(db).parent / room_output.SPEAKERS_FILENAME


def _applied(request: Request) -> dict[str, Any] | None:
    """The page's last published ``room_output``, or None when no fresh mirror carries one."""
    mirror = getattr(request.app.state, "ui_mirror", None)
    if not isinstance(mirror, dict):
        return None
    age_s = monotonic() - float(getattr(request.app.state, "ui_mirror_received_monotonic", float("-inf")))
    if age_s > b2b_peer.MAX_MIRROR_AGE_S:
        return None
    return room_output.shape_room_output(mirror.get("room_output"))


def _speakers_out(request: Request) -> dict[str, Any]:
    try:
        speakers_on, source = room_output.read_speakers(_speakers_path(request))
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=500, detail={"code": "bad_speakers_store", "message": str(exc)}) from exc
    applied = _applied(request)
    return {
        "speakers_on": speakers_on,
        "source": source,
        "applied": applied,
        # The page converges within one poll; false for longer means the page is not obeying.
        "converged": None if applied is None else applied["speakers_on"] == speakers_on,
    }


@router.get("/speakers")
def api_b2b_speakers(request: Request) -> dict[str, Any]:
    """This laptop's Speakers switch, where it comes from, and what the page has applied."""
    return _speakers_out(request)


@router.put("/speakers")
def api_b2b_speakers_set(request: Request, body: SpeakersIn) -> dict[str, Any]:
    """Turn this laptop's room output on or off. The headphone CUE/MIX keeps hearing master."""
    room_output.write_speakers(_speakers_path(request), body.speakers_on)
    return _speakers_out(request)


@router.delete("/speakers")
def api_b2b_speakers_clear(request: Request) -> dict[str, Any]:
    """B2BROOM-05: forget the stored Speakers choice (back to ``source: unset``, speakers on).
    ``cleared`` says whether there was a stored choice to forget."""
    cleared = room_output.clear_speakers(_speakers_path(request))
    return {**_speakers_out(request), "cleared": cleared}


def _peer_side(request: Request) -> dict[str, Any]:
    """The peer's speakers flag (or ``absent`` / None) plus why, via the PEER row's proxy."""
    try:
        answer = b2b_peer.api_b2b_peer_now_playing(request, with_overview=0)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"code": None, "message": str(exc.detail)}
        if exc.status_code == 403 or detail.get("code") == "no_peer_url":
            return {"speakers_on": room_output.PEER_ABSENT, "room": None, "reason": detail.get("code") or "flag_off"}
        return {"speakers_on": None, "room": None, "reason": detail.get("code")}
    peer = answer["peer"]
    room = room_output.shape_room_output(peer.get("room"))
    if peer.get("stale") is True:
        return {"speakers_on": None, "room": room, "reason": "stale", "machine": peer.get("machine")}
    if room is None:
        return {"speakers_on": None, "room": None, "reason": "not_reported", "machine": peer.get("machine")}
    return {"speakers_on": room["speakers_on"], "room": room, "reason": None, "machine": peer.get("machine")}


@router.get("/room")
def api_b2b_room(request: Request) -> dict[str, Any]:
    """Which laptop plays to the room: this_laptop, their_laptop, both, none, or unknown."""
    local = _speakers_out(request)
    peer = _peer_side(request)
    applied = local["applied"]
    verdict = room_output.room_verdict(None if applied is None else applied["speakers_on"], peer["speakers_on"])
    return {**verdict, "local": local, "peer": peer}
