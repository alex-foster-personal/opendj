"""Control-event and Open DJ observation ingest routes."""

from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import paths as sets_paths
from .api_deps import _recorder_service
from .recorder_service import RecorderConflict
from .sources.control_event_source import ControlEventIngestError, ControlEventSource
from .sources.opendj_source import SOURCE_NAME as OPENDJ_SOURCE_NAME
from .sources.opendj_source import DeckObservationError
from .state import SetsState

router = APIRouter()


class ControlEventsRequest(BaseModel):
    """A batch of control-event v2 rows, oldest (lowest seq) first."""

    session_id: str = Field(min_length=1, max_length=64)
    events: list[dict[str, Any]] = Field(min_length=1, max_length=600)


class DeckObservationsRequest(BaseModel):
    """A batch of Open DJ deck-state snapshots, oldest first.

    Snapshots stay untyped here on purpose. Pydantic would happily
    coerce the string "false" into ``False`` and 0 into ``0.0``, which
    is exactly the quiet reinterpretation this pipeline must not do, so
    validation belongs to :func:`~apps.sets.sources.opendj_wire.parse_snapshot`
    alone rather than being split across two disagreeing contracts.

    The cap is ten minutes of a 1 s cadence: enough for a tab that was
    backgrounded to flush its buffer, small enough to bound one request.
    """

    snapshots: list[dict[str, Any]] = Field(min_length=1, max_length=600)

    #: The recording these snapshots were sampled under. REQUIRED.
    #:
    #: The only thing that can bind a batch to a set. The client cannot do it:
    #: it can re-read the recorder before posting, and the recording can still
    #: stop and be replaced between that read and this request landing, or the
    #: post can come from a `pagehide` flush that never re-read anything. Both
    #: file one set's playback under another, and both are invisible from
    #: either side. Sent, it is checked below, where the answer cannot change
    #: underneath the caller.
    #:
    #: It was optional for one round, so an already-open browser running the
    #: shipped emitter would keep posting. That is the fallback that masks a
    #: failure: an unbound batch is not "compatible", it is a batch nobody can
    #: say belongs to this set, and accepting it files a dead session's
    #: playback under whichever set is recording now - silently, and exactly
    #: in the window where a stale tab is most likely. Codex found it on #709.
    #: A stale client now gets 422 and its user reloads, which is a loud,
    #: recoverable failure instead of a quiet, permanent one.
    session_id: str = Field(min_length=1, max_length=64)


def _opendj_source(request: Request) -> Any:
    """The live Open DJ observer, or a 409 explaining why there isn't one."""
    try:
        return _recorder_service(request).active_source(OPENDJ_SOURCE_NAME)
    except RecorderConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


_CONTROL_EVENT_SOURCES: dict[str, ControlEventSource] = {}
_CONTROL_EVENT_SOURCES_LOCK = threading.Lock()


def _control_event_source(request: Request, session_id: str) -> ControlEventSource:
    service = _recorder_service(request)
    with service._lock:
        recorder = service._recorder
        if recorder is None:
            raise HTTPException(
                status_code=409,
                detail="no HTTP-owned recorder is active; control events need a live REC session",
            )
        if recorder.session_id != session_id:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"events were sampled under session {session_id!r} but {recorder.session_id!r} is recording now"
                ),
            )
        db_path = service.db_path
        session_dir = sets_paths.session_dir(session_id, root=service.sets_root)
    with _CONTROL_EVENT_SOURCES_LOCK:
        existing = _CONTROL_EVENT_SOURCES.get(session_id)
        if existing is not None:
            return existing
        source = ControlEventSource(
            session_id=session_id,
            state=SetsState(db_path=db_path),
            session_dir=session_dir,
        )
        _CONTROL_EVENT_SOURCES[session_id] = source
        return source


@router.post("/control-events", status_code=202)
async def api_submit_control_events(
    request: Request,
    body: ControlEventsRequest,
) -> dict[str, Any]:
    """Ingest page-owned control moves into controls.jsonl and sets.db."""
    source = _control_event_source(request, body.session_id)
    try:
        accepted = source.submit_many(body.events)
    except ControlEventIngestError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"accepted": accepted, "session_id": body.session_id}


# ---------------------------------------------------------------------------
# Open DJ own-deck observations
# ---------------------------------------------------------------------------


@router.post("/deck-observations", status_code=202)
async def api_submit_deck_observations(
    request: Request,
    body: DeckObservationsRequest,
) -> dict[str, Any]:
    """Ingest Open DJ deck-state snapshots into the live recording.

    The browser posts here on a timer; any agent can post the same
    payload, which is what keeps this flow drivable without a UI.
    Bad snapshots are rejected 422 rather than dropped, because a
    silently discarded observation is an under-counted set.
    """
    source = _opendj_source(request)
    if body.session_id != source.session_id:
        # A backlog that outlived its recording. Refusing is the only place
        # this can be caught: by the time the request arrives the client's own
        # check is already stale. 409 rather than 422 because the payload is
        # perfectly well formed -- it just belongs to a set that is over.
        detail = (
            f"snapshots were sampled under session {body.session_id!r} but "
            f"{source.session_id!r} is recording now; discarded rather than "
            "recorded against the wrong set"
        )
        source.note_last_error(detail)
        raise HTTPException(status_code=409, detail=detail)
    try:
        accepted = source.submit_many(body.snapshots)
    except DeckObservationError as exc:
        message = str(exc)
        source.note_last_error(message)
        raise HTTPException(status_code=422, detail=message) from exc
    return {"accepted": accepted, "status": source.status()}


@router.get("/deck-observations")
async def api_deck_observation_status(request: Request) -> dict[str, Any]:
    """Why a row did or did not appear: per-deck dwell against the threshold."""
    return _opendj_source(request).status()


__all__ = ["_CONTROL_EVENT_SOURCES", "ControlEventsRequest", "DeckObservationsRequest", "router"]
