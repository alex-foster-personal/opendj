"""The Set notes pad's on-screen state over HTTP (SETNOTE-16252): open, shown scope, geometry, dark paper.

The pad keeps this in the window's localStorage; the window reports each
change here (``source: "ui"``) so ``GET /api/v1/set-notes-pad`` answers what
is on screen, and an agent's write (``source: "agent"``) is published as a
``set_notes`` change with the reserved id ``@pad`` so the open window
applies it. Every pad action in the UI has this one call: show, hide, pick
a scope, move, resize, dark paper. The state is the window's, so it lives in
memory and the window's first report after a start replaces the default.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from apps.shared.events import publish

from .store import validate_scope

PAD_EVENT_ID = "@pad"
MIN_PAD_W = 220
MIN_PAD_H = 160
_LOCK = threading.Lock()


class SetNotesPadOut(BaseModel):
    open: bool
    scope: str
    x: int | None
    y: int | None
    w: int | None
    h: int | None
    dark: bool
    reported_by_ui: bool = Field(description="False until the window has reported its pad since the engine started.")
    updated_at: str | None


class SetNotesPadIn(BaseModel):
    open: bool | None = None
    scope: str | None = None
    x: int | None = None
    y: int | None = None
    w: int | None = Field(default=None, ge=MIN_PAD_W)
    h: int | None = Field(default=None, ge=MIN_PAD_H)
    dark: bool | None = None
    source: Literal["ui", "agent"] = Field(
        default="agent", description="ui: the window reporting what it shows; agent: a request the window applies."
    )


def _initial() -> SetNotesPadOut:
    return SetNotesPadOut(
        open=False, scope="scratch", x=None, y=None, w=None, h=None, dark=False, reported_by_ui=False, updated_at=None
    )


def _current(request: Request) -> SetNotesPadOut:
    state = getattr(request.app.state, "set_notes_pad", None)
    return state if isinstance(state, SetNotesPadOut) else _initial()


def create_pad_router() -> APIRouter:
    router = APIRouter(prefix="/set-notes-pad", tags=["set-notes"])

    @router.get("", response_model=SetNotesPadOut, operation_id="get_set_notes_pad")
    def get_pad(request: Request) -> SetNotesPadOut:
        return _current(request)

    @router.put("", response_model=SetNotesPadOut, operation_id="put_set_notes_pad")
    def put_pad(body: SetNotesPadIn, request: Request) -> SetNotesPadOut:
        changes = body.model_dump(exclude_none=True, exclude={"source"})
        if "scope" in changes:
            try:
                validate_scope(changes["scope"])
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail={"error": "invalid_scope", "message": str(exc)},
                ) from exc
        if not changes:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"error": "invalid_request", "message": "give at least one of open, scope, x, y, w, h, dark"},
            )
        with _LOCK:
            merged = _current(request).model_copy(update=changes)
            merged.updated_at = datetime.now(UTC).isoformat()
            merged.reported_by_ui = merged.reported_by_ui or body.source == "ui"
            request.app.state.set_notes_pad = merged
        if body.source == "agent":
            publish("library.changed", {"kind": "set_notes", "ids": [PAD_EVENT_ID]})
        return merged

    return router


__all__ = ["MIN_PAD_H", "MIN_PAD_W", "PAD_EVENT_ID", "SetNotesPadIn", "SetNotesPadOut", "create_pad_router"]
