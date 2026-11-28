"""Tracklist, SoundCloud export and split-recording routes."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from . import paths as sets_paths
from .api_deps import (
    _hidden_stable_ids_for_request,
    _session_or_not_found,
    _sets_root,
    _share_visible_session,
)
from .soundcloud_export import LICENSING_REMINDER, SessionNotFound, SoundcloudExport, build_soundcloud_export
from .split_tracks import SplitRefused, split_recording
from .tracklist_export import (
    FILE_FORMATS,
    LibraryTrack,
    TracklistFormat,
    TrackLookup,
    build_tracklist,
    render_tracklist,
    tracklist_filename,
    tracklist_media_type,
)

router = APIRouter()
_LOG = logging.getLogger(__name__)


class SoundcloudTracklistRowModel(BaseModel):
    timestamp_s: float
    timestamp_label: str
    title: str | None
    artist: str | None
    track_stable_id: str | None
    source: str | None
    deck: str | None
    display_name: str


class SoundcloudExportResponse(BaseModel):
    kind: Literal["metadata_only"]
    session_id: str
    audio_upload: Literal["not_offered"]
    takeover: Literal["not_offered"]
    rights_position: Literal["unsettled"]
    licensing_reminder: str
    tracklist: list[SoundcloudTracklistRowModel]
    comment: str | None = None
    acknowledged: bool | None = None


class SoundcloudExportAckRequest(BaseModel):
    acknowledge_rights: bool = False


class TracklistRowModel(BaseModel):
    position: int
    start_s: float
    start_label: str
    artist: str | None
    title: str | None
    display_name: str
    key: str | None
    played_s: float | None
    played_label: str | None
    transition_label: str | None
    hidden: bool
    track_stable_id: str | None
    source: str | None
    deck: str | None
    duration_ms: int | None


class TracklistResponse(BaseModel):
    session_id: str
    rows: list[TracklistRowModel]


class SplitRequest(BaseModel):
    out_dir: str | None = None


class TrackFileResponse(BaseModel):
    name: str
    path: str
    start_t_s: float
    duration_s: float
    size_bytes: int


class SplitResponse(BaseModel):
    session_id: str
    track_files: list[TrackFileResponse]


def _soundcloud_export_or_error(request: Request, session_id: str) -> SoundcloudExport:
    try:
        return build_soundcloud_export(
            session_id,
            sets_root=_sets_root(request),
            hidden_stable_ids=_hidden_stable_ids_for_request(request),
        )
    except sets_paths.SessionPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="session not found") from exc


def _library_lookup(request: Request) -> TrackLookup | None:
    backend = getattr(request.app.state, "backend", None)
    bulk = getattr(backend, "get_tracks_bulk", None)
    if not callable(bulk):
        return None

    def lookup(ids: Sequence[str]) -> Mapping[str, LibraryTrack]:
        try:
            raw = bulk(list(ids))
        except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            _LOG.warning("tracklist library lookup failed: %s", exc)
            return {}
        out: dict[str, LibraryTrack] = {}
        for stable_id, track in raw.items():
            if not isinstance(stable_id, str):
                continue
            artist = getattr(track, "artist", None)
            title = getattr(track, "title", None)
            key = getattr(track, "key", None)
            duration_ms = getattr(track, "duration_ms", None)
            file_path = getattr(track, "file_path", None)
            out[stable_id] = LibraryTrack(
                artist=artist if isinstance(artist, str) else None,
                title=title if isinstance(title, str) else None,
                key=key if isinstance(key, str) else None,
                duration_ms=duration_ms if isinstance(duration_ms, int) else None,
                file_path=file_path if isinstance(file_path, str) else None,
            )
        return out

    return lookup


async def _tracklist_or_error(
    request: Request,
    session_id: str,
    *,
    with_library: bool,
) -> Any:
    _share_visible_session(request, session_id)
    lookup = _library_lookup(request) if with_library else None

    def _build() -> Any:
        return build_tracklist(
            session_id,
            sets_root=_sets_root(request),
            track_lookup=lookup,
        )

    try:
        return await run_in_threadpool(_build)
    except sets_paths.SessionPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="session not found") from exc


@router.get("/{session_id}/tracklist", response_model=TracklistResponse)
async def api_get_tracklist(request: Request, session_id: str) -> JSONResponse:
    tracklist = await _tracklist_or_error(request, session_id, with_library=True)
    return JSONResponse(tracklist.to_dict())


@router.get(
    "/{session_id}/tracklist.{fmt}",
    response_class=Response,
    responses={
        200: {
            "content": {
                "text/plain": {},
                "text/markdown": {},
                "text/csv": {},
                "application/x-cue": {},
                "audio/x-mpegurl": {},
            }
        }
    },
)
async def api_get_tracklist_export(
    request: Request,
    session_id: str,
    fmt: TracklistFormat,
    acknowledge_rights: bool = Query(False),
) -> Response:
    if fmt not in (*FILE_FORMATS, "txt", "md", "csv", "timestamped", "soundcloud"):
        raise HTTPException(status_code=422, detail="unknown export format")
    if fmt in FILE_FORMATS and getattr(request.state, "share_audience", "local") == "share":
        raise HTTPException(status_code=404, detail="session not found")
    if fmt == "soundcloud" and not acknowledge_rights:
        raise HTTPException(status_code=400, detail=LICENSING_REMINDER)
    with_library = fmt == "m3u8"
    tracklist = await _tracklist_or_error(request, session_id, with_library=with_library)
    body = render_tracklist(tracklist, fmt)
    media = tracklist_media_type(fmt)
    name = tracklist_filename(session_id, fmt).replace('"', "_")
    return Response(
        content=body,
        media_type=f"{media}; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get(
    "/{session_id}/soundcloud-export",
    response_model=SoundcloudExportResponse,
)
async def api_get_soundcloud_export(request: Request, session_id: str) -> JSONResponse:
    export = _soundcloud_export_or_error(request, session_id)
    return JSONResponse(export.to_dict(include_comment=True))


@router.post(
    "/{session_id}/soundcloud-export",
    response_model=SoundcloudExportResponse,
)
async def api_post_soundcloud_export(
    request: Request,
    session_id: str,
    body: SoundcloudExportAckRequest,
) -> JSONResponse:
    export = _soundcloud_export_or_error(request, session_id)
    if not body.acknowledge_rights:
        return JSONResponse(export.to_dict(include_comment=False), status_code=400)
    payload = export.to_dict(include_comment=True)
    payload["acknowledged"] = True
    return JSONResponse(payload)


@router.post("/{session_id}/split", response_model=SplitResponse)
async def api_split_tracks(
    request: Request,
    session_id: str,
    body: SplitRequest | None = None,
) -> SplitResponse:
    _session_or_not_found(request, session_id)
    out_dir: Path | None = None
    if body is not None and body.out_dir is not None:
        if "\x00" in body.out_dir:
            raise HTTPException(status_code=422, detail="out_dir must be an absolute path")
        candidate = Path(body.out_dir)
        if not candidate.is_absolute():
            raise HTTPException(status_code=422, detail="out_dir must be an absolute path")
        out_dir = candidate
    try:
        files = await run_in_threadpool(
            split_recording,
            session_id,
            sets_root=_sets_root(request),
            out_dir=out_dir,
        )
    except sets_paths.SessionPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="session not found") from exc
    except SplitRefused as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return SplitResponse(
        session_id=session_id,
        track_files=[TrackFileResponse(**f.__dict__) for f in files],
    )


__all__ = [
    "SoundcloudExportAckRequest",
    "SoundcloudExportResponse",
    "SoundcloudTracklistRowModel",
    "SplitRequest",
    "SplitResponse",
    "TrackFileResponse",
    "TracklistResponse",
    "TracklistRowModel",
    "router",
]
