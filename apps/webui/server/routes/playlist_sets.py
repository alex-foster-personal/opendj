"""Playlist-set HTTP endpoints (SET-05, SET-6586 routes).

SET-05 performance objects use ``playlist_sets`` tables, not PLAY-01
``play_orders`` and not SET-01 recorded ``sets``.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from apps.shared.events import publish
from apps.shared.playlist_sets import (
    UnknownTracksError,
    create_playlist_set,
    list_playlist_sets,
    load_playlist_set,
    record_run,
    remove_set_entry,
    replace_set_entries,
    update_set_parts,
)
from apps.shared.playlist_sets.schema import apply_playlist_set_migrations
from apps.shared.state import db as state_db

from ..backend import StateBackend
from ..deps import get_read_state, get_write_state

router = APIRouter(prefix="/playlists", tags=["playlist-sets"])
MOUNT_UNDER_API_PREFIX = True


class PlaylistSetEntryOut(BaseModel):
    stable_id: str
    position: int


class PlaylistSetRunOut(BaseModel):
    id: int
    kind: Literal["practice", "performance"]
    created_at: str


class PlaylistSetOut(BaseModel):
    id: int
    playlist_id: str
    name: str
    play_count: int
    entries: list[PlaylistSetEntryOut]
    parts: list[int] = Field(
        default_factory=list,
        description="Component ids of the set's route (SET-6586); empty for a snapshot set.",
    )
    created_at: str
    updated_at: str
    runs: list[PlaylistSetRunOut] | None = None


class PlaylistSetListOut(BaseModel):
    sets: list[PlaylistSetOut]


class PlaylistSetCreateIn(BaseModel):
    name: str = Field(min_length=1)
    from_play_order: str | None = None
    parts: list[int] | None = Field(
        default=None, description="A route of component ids, instead of a snapshot (SET-6586)."
    )
    stable_ids: list[str] | None = Field(
        default=None,
        description="The playlist's own tracks in this exact order, instead of its current order (SET-16245).",
    )


class PlaylistSetEntriesIn(BaseModel):
    stable_ids: list[str] = Field(min_length=1)


class PlaylistSetEntriesOut(PlaylistSetOut):
    previous_stable_ids: list[str] = Field(
        description="The order before this call; PUT it back to undo (SET-16245)."
    )


class PlaylistSetRunIn(BaseModel):
    kind: Literal["practice", "performance"]
    played_parts: list[int] | None = Field(
        default=None,
        description="The route actually played, when an ending was picked live (SET-6586).",
    )


class PlaylistSetPartsIn(BaseModel):
    parts: list[int] = Field(min_length=1)


class PlaylistSetRunResultOut(BaseModel):
    set_id: int
    kind: Literal["practice", "performance"]
    play_count: int


def _state_db_path(request: Request) -> Path:
    return Path(getattr(request.app.state, "state_db_path", "private-path-redacted"))


def _open_conn(request: Request) -> sqlite3.Connection:
    db_path = _state_db_path(request)
    if not db_path.exists():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "state_db_missing", "message": f"missing {db_path}"},
        )
    conn = state_db.open_rw(db_path)
    apply_playlist_set_migrations(conn)
    return conn


def _to_out(ps, *, include_runs: bool = False) -> PlaylistSetOut:
    runs = None
    if include_runs:
        runs = [
            PlaylistSetRunOut(id=r.id, kind=r.kind, created_at=r.created_at)
            for r in ps.runs
        ]
    return PlaylistSetOut(
        id=ps.id,
        playlist_id=ps.playlist_id,
        name=ps.name,
        play_count=ps.play_count,
        entries=[
            PlaylistSetEntryOut(stable_id=e.stable_id, position=e.position)
            for e in ps.entries
        ],
        parts=list(ps.parts),
        created_at=ps.created_at,
        updated_at=ps.updated_at,
        runs=runs,
    )


def _ensure_playlist(backend: StateBackend, playlist_id: str) -> None:
    try:
        backend.get_playlist(playlist_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "not_found"},
        ) from None


def _publish_changed(playlist_id: str, set_id: int) -> None:
    publish(
        "library.changed",
        {"kind": "playlist_sets", "ids": [playlist_id, str(set_id)]},
    )


@router.get(
    "/{playlist_id}/sets",
    response_model=PlaylistSetListOut,
    operation_id="list_playlist_sets",
)
def list_sets(
    playlist_id: str,
    request: Request,
    backend: Annotated[StateBackend, Depends(get_read_state)],
) -> PlaylistSetListOut:
    _ensure_playlist(backend, playlist_id)
    conn = _open_conn(request)
    try:
        sets = list_playlist_sets(conn, playlist_id)
        return PlaylistSetListOut(sets=[_to_out(s) for s in sets])
    finally:
        conn.close()


@router.post(
    "/{playlist_id}/sets",
    response_model=PlaylistSetOut,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_playlist_set",
)
def create_set(
    playlist_id: str,
    body: PlaylistSetCreateIn,
    request: Request,
    _backend: Annotated[StateBackend, Depends(get_write_state)],
    backend: Annotated[StateBackend, Depends(get_read_state)],
) -> PlaylistSetOut:
    _ensure_playlist(backend, playlist_id)
    conn = _open_conn(request)
    try:
        try:
            set_id = create_playlist_set(
                conn,
                playlist_id,
                body.name,
                from_play_order=body.from_play_order,
                parts=body.parts,
                stable_ids=body.stable_ids,
            )
            conn.commit()
        except UnknownTracksError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"error": "unknown_tracks", "message": str(exc)},
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"error": "invalid_request", "message": str(exc)},
            ) from exc
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "not_found", "message": str(exc)},
            ) from exc
        except sqlite3.IntegrityError:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"error": "conflict"},
            ) from None
        ps = load_playlist_set(conn, set_id)
        _publish_changed(playlist_id, set_id)
        return _to_out(ps)
    finally:
        conn.close()


@router.get(
    "/{playlist_id}/sets/{set_id}",
    response_model=PlaylistSetOut,
    operation_id="get_playlist_set",
)
def get_set(
    playlist_id: str,
    set_id: int,
    request: Request,
    backend: Annotated[StateBackend, Depends(get_read_state)],
) -> PlaylistSetOut:
    _ensure_playlist(backend, playlist_id)
    conn = _open_conn(request)
    try:
        try:
            ps = load_playlist_set(conn, set_id, include_runs=True)
        except LookupError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "not_found"},
            ) from None
        if ps.playlist_id != playlist_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "not_found"},
            )
        return _to_out(ps, include_runs=True)
    finally:
        conn.close()


@router.post(
    "/{playlist_id}/sets/{set_id}/runs",
    response_model=PlaylistSetRunResultOut,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_playlist_set_run",
)
def create_run(
    playlist_id: str,
    set_id: int,
    body: PlaylistSetRunIn,
    request: Request,
    _backend: Annotated[StateBackend, Depends(get_write_state)],
    backend: Annotated[StateBackend, Depends(get_read_state)],
) -> PlaylistSetRunResultOut:
    _ensure_playlist(backend, playlist_id)
    conn = _open_conn(request)
    try:
        try:
            ps = load_playlist_set(conn, set_id)
        except LookupError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "not_found"},
            ) from None
        if ps.playlist_id != playlist_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "not_found"},
            )
        try:
            play_count = record_run(
                conn, set_id, body.kind, played_parts=body.played_parts
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"error": "invalid_request", "message": str(exc)},
            ) from exc
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "not_found", "message": str(exc)},
            ) from exc
        conn.commit()
        _publish_changed(playlist_id, set_id)
        return PlaylistSetRunResultOut(
            set_id=set_id, kind=body.kind, play_count=play_count
        )
    finally:
        conn.close()


@router.delete(
    "/{playlist_id}/sets/{set_id}/entries/{position}",
    response_model=PlaylistSetOut,
    operation_id="remove_playlist_set_entry",
)
def remove_entry(
    playlist_id: str,
    set_id: int,
    position: int,
    request: Request,
    _backend: Annotated[StateBackend, Depends(get_write_state)],
    backend: Annotated[StateBackend, Depends(get_read_state)],
) -> PlaylistSetOut:
    """Remove one snapshot entry at ``position`` without touching memberships or runs."""
    _ensure_playlist(backend, playlist_id)
    conn = _open_conn(request)
    try:
        try:
            ps = load_playlist_set(conn, set_id)
        except LookupError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "not_found"},
            ) from None
        if ps.playlist_id != playlist_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "not_found"},
            )
        try:
            updated = remove_set_entry(conn, set_id, position)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"error": "invalid_request", "message": str(exc)},
            ) from exc
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "not_found", "message": str(exc)},
            ) from exc
        _publish_changed(playlist_id, set_id)
        return _to_out(updated)
    finally:
        conn.close()


@router.put(
    "/{playlist_id}/sets/{set_id}/entries",
    response_model=PlaylistSetEntriesOut,
    operation_id="replace_playlist_set_entries",
)
def replace_entries(
    playlist_id: str,
    set_id: int,
    body: PlaylistSetEntriesIn,
    request: Request,
    _backend: Annotated[StateBackend, Depends(get_write_state)],
    backend: Annotated[StateBackend, Depends(get_read_state)],
) -> PlaylistSetEntriesOut:
    """Replace a snapshot set's running order with ``stable_ids`` (SET-16245); answers the previous order."""
    _ensure_playlist(backend, playlist_id)
    conn = _open_conn(request)
    try:
        try:
            ps = load_playlist_set(conn, set_id)
        except LookupError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"error": "not_found"}) from None
        if ps.playlist_id != playlist_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"error": "not_found"})
        try:
            updated, previous = replace_set_entries(conn, set_id, body.stable_ids)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"error": "invalid_request", "message": str(exc)},
            ) from exc
        except UnknownTracksError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"error": "unknown_tracks", "message": str(exc)},
            ) from exc
        _publish_changed(playlist_id, set_id)
        return PlaylistSetEntriesOut(**_to_out(updated).model_dump(), previous_stable_ids=previous)
    finally:
        conn.close()


@router.put(
    "/{playlist_id}/sets/{set_id}/parts",
    response_model=PlaylistSetOut,
    operation_id="update_playlist_set_parts",
)
def update_parts(
    playlist_id: str,
    set_id: int,
    body: PlaylistSetPartsIn,
    request: Request,
    _backend: Annotated[StateBackend, Depends(get_write_state)],
    backend: Annotated[StateBackend, Depends(get_read_state)],
) -> PlaylistSetOut:
    """Replace a set's route (SET-6586). Past runs keep what they played."""
    _ensure_playlist(backend, playlist_id)
    conn = _open_conn(request)
    try:
        try:
            ps = load_playlist_set(conn, set_id)
        except LookupError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "not_found"},
            ) from None
        if ps.playlist_id != playlist_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "not_found"},
            )
        try:
            updated = update_set_parts(conn, set_id, body.parts)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"error": "invalid_request", "message": str(exc)},
            ) from exc
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "not_found", "message": str(exc)},
            ) from exc
        _publish_changed(playlist_id, set_id)
        return _to_out(updated)
    finally:
        conn.close()
