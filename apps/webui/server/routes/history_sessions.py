"""Read projections of the durable current tracker and canonical recorded-set plays."""

from __future__ import annotations

import sqlite3
import stat
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from apps.sets import paths as sets_paths
from apps.sets.api_deps import _sets_root
from apps.sets.record_timeline import TimelineCorruptionError
from apps.sets.soundcloud_export import SoundcloudExportError
from apps.sets.state import SessionRow, SetsState
from apps.sets.track_history import session_track_plays

from ..backend import StateBackend
from ..deps import get_read_state
from ..session_played import SessionPlayedCorrupt, SessionPlayedOut, _store

router = APIRouter()


class HistorySessionSummaryOut(BaseModel):
    source: Literal["current", "set"]
    session_id: str | None
    started_at: str | None
    ended_at: str | None
    count: int
    expired: bool


class HistorySessionPlayOut(BaseModel):
    position: int
    stable_id: str
    played_at: str
    deck: str | None
    source: str | None


class HistorySessionDetailOut(BaseModel):
    summary: HistorySessionSummaryOut
    plays: list[HistorySessionPlayOut]


class HistorySessionsOut(BaseModel):
    current: HistorySessionSummaryOut | None
    sessions: list[HistorySessionSummaryOut]


_READ_ERRORS = (
    OSError,
    sqlite3.Error,
    SessionPlayedCorrupt,
    TimelineCorruptionError,
    SoundcloudExportError,
    ValueError,
    KeyError,
    TypeError,
    OverflowError,
)


def _read_failed(error: Exception) -> HTTPException:
    return HTTPException(status_code=500, detail=f"session history read failed: {error}")


def _timestamp(value: str) -> str:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"session history timestamp requires a timezone: {value!r}")
    return value


def _milliseconds(value: int) -> str:
    return datetime.fromtimestamp(value / 1000, tz=UTC).isoformat()


def _current_detail(request: Request) -> HistorySessionDetailOut:
    store = _store(request)
    try:
        if not stat.S_ISREG(store.path.stat().st_mode):
            raise ValueError("session played path is not a regular file")
    except FileNotFoundError:
        pass
    doc = SessionPlayedOut.model_validate(store.status(now_ms=int(time.time() * 1000)))
    plays = [
        HistorySessionPlayOut(
            position=index,
            stable_id=row.stable_id,
            played_at=_milliseconds(row.at_ms),
            deck=None,
            source=None,
        )
        for index, row in enumerate(doc.played, start=1)
    ]
    return HistorySessionDetailOut(
        summary=HistorySessionSummaryOut(
            source="current",
            session_id=doc.session_id,
            started_at=_milliseconds(doc.started_at_ms) if doc.started_at_ms is not None else None,
            ended_at=None,
            count=len(plays),
            expired=doc.expired,
        ),
        plays=plays,
    )


def _sets_state(request: Request) -> tuple[Path, SetsState | None]:
    root = sets_paths.resolve_sets_root(_sets_root(request))
    path = root / "sets.db"
    # Reading an unused source must not create its data directory or a new database.
    try:
        path.stat()
    except FileNotFoundError:
        return root, None
    return root, SetsState(db_path=path)


def _set_detail(session: SessionRow, root: Path, state: SetsState) -> HistorySessionDetailOut:
    plays = [
        HistorySessionPlayOut(
            position=play.position,
            stable_id=play.stable_id,
            played_at=_timestamp(play.played_at),
            deck=play.deck,
            source=play.source,
        )
        for play in session_track_plays(session.session_id, state=state, sets_root=root)
    ]
    return HistorySessionDetailOut(
        summary=HistorySessionSummaryOut(
            source="set",
            session_id=session.session_id,
            started_at=_timestamp(session.started_at),
            ended_at=_timestamp(session.ended_at) if session.ended_at is not None else None,
            count=len(plays),
            expired=False,
        ),
        plays=plays,
    )


def _session_order(summary: HistorySessionSummaryOut) -> tuple[datetime, str]:
    if summary.started_at is None or summary.session_id is None:
        raise ValueError("recorded session requires a start time and id")
    return datetime.fromisoformat(summary.started_at), summary.session_id


@router.get("/sessions", response_model=HistorySessionsOut)
def list_history_sessions(
    request: Request,
    _backend: StateBackend = Depends(get_read_state),  # noqa: B008
) -> HistorySessionsOut:
    """Current nonempty tracker, then recorded sets with kept collection-joinable plays."""
    try:
        current = _current_detail(request).summary
        root, state = _sets_state(request)
        sessions = (
            [] if state is None else [_set_detail(session, root, state).summary for session in state.list_sessions()]
        )
        sessions = [session for session in sessions if session.count]
        sessions.sort(key=_session_order, reverse=True)
        return HistorySessionsOut(current=current if current.count else None, sessions=sessions)
    except _READ_ERRORS as error:
        raise _read_failed(error) from error


@router.get("/sessions/current", response_model=HistorySessionDetailOut)
def get_current_history_session(
    request: Request,
    _backend: StateBackend = Depends(get_read_state),  # noqa: B008
) -> HistorySessionDetailOut:
    """The retained current tracker, including an expired tracker or an empty initial state."""
    try:
        return _current_detail(request)
    except _READ_ERRORS as error:
        raise _read_failed(error) from error


@router.get("/sessions/sets/{session_id}", response_model=HistorySessionDetailOut)
def get_recorded_history_session(
    session_id: str,
    request: Request,
    _backend: StateBackend = Depends(get_read_state),  # noqa: B008
) -> HistorySessionDetailOut:
    """One sqlite session's canonical kept plays, whether or not it has a manifest."""
    try:
        root, state = _sets_state(request)
        sets_paths.session_dir(session_id, root=root)
    except sets_paths.SessionPathError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except _READ_ERRORS as error:
        raise _read_failed(error) from error
    try:
        if state is None:
            raise HTTPException(status_code=404, detail="recorded session not found")
        session = state.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="recorded session not found")
        return _set_detail(session, root, state)
    except _READ_ERRORS as error:
        raise _read_failed(error) from error
