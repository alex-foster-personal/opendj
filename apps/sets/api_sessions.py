"""Session import, export, listing and timeline routes."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from apps.shared.state.tracklist_hidden import HIDDEN_LABEL

from . import paths as sets_paths
from . import portable
from .api_deps import _hidden_stable_ids_for_request, _session_or_not_found, _sets_root, _share_visible_session
from .audio import list_segments
from .record import TimelineCorruptionError, TimelineJsonl
from .sessions import list_sessions, summary_to_dict

router = APIRouter()
_SHARE_TRACK_VALUE_FIELDS = ("title", "artist", "album")


def _share_timeline_event(
    event: object,
    hidden_stable_ids: frozenset[str],
) -> dict[str, object] | None:
    """Return the public projection of one track-load event, never diagnostics."""
    if not isinstance(event, dict) or event.get("action") != "track_loaded":
        return None
    value = event.get("value")
    public_value = {
        field: value[field]
        for field in _SHARE_TRACK_VALUE_FIELDS
        if isinstance(value, dict) and isinstance(value.get(field), str)
    }
    stable_id = event.get("track_stable_id")
    if isinstance(stable_id, str) and stable_id in hidden_stable_ids:
        public_value = {"title": HIDDEN_LABEL, "artist": HIDDEN_LABEL}
    return {
        field: event.get(field)
        for field in (
            "session_id",
            "timestamp_s",
            "wall_clock",
            "action",
            "source",
            "deck",
            "track_stable_id",
        )
    } | {"value": public_value}


def _redact_timeline_line(line: str, hidden_stable_ids: frozenset[str]) -> str:
    """Re-encode one timeline.jsonl line when any loaded track is hidden."""
    if not hidden_stable_ids or not line.strip():
        return line
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        return line
    stable_id = event.get("track_stable_id")
    value = event.get("value")
    if isinstance(stable_id, str) and stable_id in hidden_stable_ids and isinstance(value, dict):
        redacted = dict(event)
        public_value = {**value, "title": HIDDEN_LABEL, "artist": HIDDEN_LABEL}
        public_value.pop("album", None)
        redacted["value"] = public_value
        return json.dumps(redacted, separators=(",", ":"))
    public = _share_timeline_event(event, hidden_stable_ids)
    if public is None:
        return line
    return json.dumps(public, separators=(",", ":"))


class SetImportResponse(BaseModel):
    session_id: str
    requested_session_id: str
    renamed: bool
    event_count: int
    message: str


def _library_track_lookup(request: Request) -> portable.TrackLookup | None:
    """Resolve artist/title/hidden from the library (#10337: tracklist_hidden)."""
    backend = getattr(request.app.state, "backend", None)
    if backend is None:
        return None

    def _lookup(ids: Sequence[str]) -> Mapping[str, portable.TrackInfo]:
        tracks = backend.get_tracks_bulk(list(ids))
        out: dict[str, portable.TrackInfo] = {}
        for stable_id, track in tracks.items():
            out[stable_id] = portable.TrackInfo(
                artist=getattr(track, "artist", None),
                title=getattr(track, "title", None),
                hidden=bool(getattr(track, "tracklist_hidden", False)),
            )
        return out

    return _lookup


def _portable_error_response(exc: portable.SetDocumentError) -> JSONResponse:
    detail: dict[str, Any] = {"code": exc.code, "message": exc.message}
    if isinstance(exc, portable.SchemaVersionUnsupported):
        detail["document_version"] = exc.document_version
        detail["supported_version"] = exc.supported_version
    elif isinstance(exc, portable.SetDocumentInvalid):
        detail["path"] = exc.path
    return JSONResponse(status_code=422, content={"detail": detail})


@router.post("/import", status_code=201, response_model=SetImportResponse)
async def api_import_set(
    request: Request,
    document: Annotated[dict[str, Any], Body()],
) -> JSONResponse:
    if getattr(request.state, "share_audience", "local") == "share":
        raise HTTPException(status_code=403, detail="share audience cannot import sets")

    def _work() -> dict[str, Any]:
        try:
            result = portable.import_set_document(document, sets_root=_sets_root(request))
        except sets_paths.SessionPathError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except portable.SetDocumentError:
            raise
        return {
            "session_id": result.session_id,
            "requested_session_id": result.requested_session_id,
            "renamed": result.renamed,
            "event_count": result.event_count,
            "message": result.message,
        }

    try:
        payload = await run_in_threadpool(_work)
    except portable.SetDocumentError as exc:
        return _portable_error_response(exc)
    except HTTPException:
        raise
    return JSONResponse(payload, status_code=201)


@router.get("/{session_id}/export")
async def api_export_set(request: Request, session_id: str) -> JSONResponse:
    if getattr(request.state, "share_audience", "local") == "share":
        raise HTTPException(status_code=404, detail="session not found")
    _session_or_not_found(request, session_id)

    def _work() -> dict[str, Any]:
        try:
            return portable.build_set_document(
                session_id,
                sets_root=_sets_root(request),
                track_lookup=_library_track_lookup(request),
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="session not found") from exc
        except portable.SessionRecording as exc:
            raise HTTPException(
                status_code=409,
                detail={"code": exc.code, "message": exc.message},
            ) from exc

    document = await run_in_threadpool(_work)
    headers = {"Content-Disposition": f'attachment; filename="{session_id}.set.json"'}
    return JSONResponse(document, headers=headers)


async def api_list_sessions(request: Request) -> JSONResponse:
    summaries = list_sessions(sets_root=_sets_root(request))
    if getattr(request.state, "share_audience", "local") == "share":
        summaries = [summary for summary in summaries if summary.share_state == "shared_cloud"]
    return JSONResponse([summary_to_dict(s) for s in summaries])


@router.get("/{session_id}")
async def api_get_session(request: Request, session_id: str) -> JSONResponse:
    session = _share_visible_session(request, session_id)
    if getattr(request.state, "share_audience", "local") == "share":
        return JSONResponse({"summary": summary_to_dict(session.summary)})
    payload: dict[str, Any] = {
        "summary": summary_to_dict(session.summary),
        "manifest": session.manifest,
        "segments": [asdict(s) for s in list_segments(session_id, sets_root=_sets_root(request))],
    }
    return JSONResponse(payload)


@router.get("/{session_id}/timeline")
async def api_timeline_stream(request: Request, session_id: str) -> StreamingResponse:
    _share_visible_session(request, session_id)

    session_dir = sets_paths.session_dir(session_id, root=_sets_root(request))
    jsonl = session_dir / "timeline.jsonl"
    if not jsonl.exists():
        # Empty timeline is valid; stream zero bytes.
        async def _empty() -> Iterable[bytes]:
            yield b""

        return StreamingResponse(_empty(), media_type="application/x-ndjson")

    try:
        TimelineJsonl(jsonl).validate()
    except TimelineCorruptionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    hidden = _hidden_stable_ids_for_request(request)
    audience = getattr(request.state, "share_audience", "local")

    if audience != "share" and not hidden:

        def _stream() -> Iterable[bytes]:
            with jsonl.open("rb") as fh:
                yield from fh

        return StreamingResponse(_stream(), media_type="application/x-ndjson")

    def _filtered_stream() -> Iterable[bytes]:
        """Share and local overlays both redact hidden tracks (NOWP-11487)."""
        nonblank = [line for line in jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
        last_index = len(nonblank) - 1
        for index, line in enumerate(nonblank):
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                if index < last_index:
                    raise
                continue
            if audience == "share":
                event = _share_timeline_event(parsed, hidden)
                if event is not None:
                    yield json.dumps(event, separators=(",", ":")).encode() + b"\n"
            else:
                yield _redact_timeline_line(line, hidden).encode() + b"\n"

    return StreamingResponse(_filtered_stream(), media_type="application/x-ndjson")


__all__ = ["SetImportResponse", "api_list_sessions", "router"]
