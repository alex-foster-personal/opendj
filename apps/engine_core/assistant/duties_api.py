"""``/api/v1/assistant/duties``: list, read, start and cancel OJ duties.

The same routes serve the OJ panel's watching line, OJ's own ``set_run`` /
``duty_list`` / ``duty_cancel`` tools, ``opendj oj duties`` and the MCP tool
``assistant_duties``, so a person, OJ and an agent see one record.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from apps.engine_core.assistant.api import _own_origin
from apps.engine_core.assistant.duties import DUTIES, DutyError, SetSpec

# ----- configuration ------------------------------------------------------
DUTIES_ROUTE: str = "/assistant/duties"
MAX_SET_TRACKS: int = 500

router = APIRouter(tags=["assistant"])


class DutyStartIn(BaseModel):
    kind: str = Field("run_set", pattern="^run_set$")
    title: str = Field(..., min_length=1, max_length=120)
    track_ids: list[str] = Field(..., min_length=1, max_length=MAX_SET_TRACKS)
    playlist_id: str | None = None
    set_id: int | None = Field(None, ge=1)
    #: Report only, never act (OJ4's hold, or an agent's dry watch).
    watch_only: bool = False
    #: The set track already playing, if any.
    current_id: str | None = None


class DutyCancelIn(BaseModel):
    reason: str = Field(default="you asked me to stop", min_length=1, max_length=200)


def _refuse(exc: DutyError) -> HTTPException:
    code = status.HTTP_404_NOT_FOUND if exc.code == "not_found" else status.HTTP_422_UNPROCESSABLE_ENTITY
    return HTTPException(status_code=code, detail={"code": exc.code, "message": str(exc)})


@router.get(DUTIES_ROUTE)
def duties_list(live: bool = False) -> dict[str, Any]:
    """Every duty this engine holds (``?live=true``: only the live ones), newest last."""
    return {"duties": [duty.out(with_events=False) for duty in DUTIES.list(live_only=live)]}


@router.get(DUTIES_ROUTE + "/{duty_id}")
def duty_read(duty_id: str) -> dict[str, Any]:
    try:
        return DUTIES.get(duty_id).out()
    except DutyError as exc:
        raise _refuse(exc) from exc


@router.post(DUTIES_ROUTE, status_code=status.HTTP_201_CREATED)
async def duty_start(payload: DutyStartIn, request: Request) -> dict[str, Any]:
    """Start watching a set; a live set duty is replaced."""
    try:
        spec = SetSpec(
            title=payload.title,
            track_ids=payload.track_ids,
            playlist_id=payload.playlist_id,
            set_id=payload.set_id,
            watch_only=payload.watch_only,
            current_id=payload.current_id,
        )
        duty = DUTIES.start(base_url=_own_origin(request), spec=spec)
    except DutyError as exc:
        raise _refuse(exc) from exc
    return duty.out()


@router.post(DUTIES_ROUTE + "/{duty_id}/cancel")
def duty_cancel(duty_id: str, payload: DutyCancelIn | None = None) -> dict[str, Any]:
    try:
        return DUTIES.cancel(duty_id, (payload or DutyCancelIn()).reason).out()
    except DutyError as exc:
        raise _refuse(exc) from exc


__all__ = ["DUTIES_ROUTE", "router"]
