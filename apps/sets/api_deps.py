"""Request-scoped dependencies shared by the composed recorded-sets routers.

Session lookup and share visibility serve session, tracklist, sharing and
controls routes. Lazy recorder-service initialization and session validation
serve recorder, stream and ingest routes. Hidden-track lookup serves session
timeline and SoundCloud export routes.
"""

from __future__ import annotations

import threading
from pathlib import Path

from fastapi import HTTPException, Request

from apps.shared.state.tracklist_hidden import hidden_stable_ids_at

from . import paths as sets_paths
from .recorder_service import RecorderService
from .sessions import Session, get_session

_SERVICE_INIT_LOCK = threading.Lock()


def _sets_root(request: Request) -> Path | None:
    root = getattr(request.app.state, "sets_root", None)
    if root is None or isinstance(root, Path):
        return root
    raise TypeError("app.state.sets_root must be pathlib.Path or None")


def _session_or_not_found(request: Request, session_id: str) -> Session:
    try:
        session = get_session(session_id, sets_root=_sets_root(request))
    except sets_paths.SessionPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    return session


def _share_visible_session(request: Request, session_id: str) -> Session:
    """Keep private set metadata invisible to a configured share host."""
    session = _session_or_not_found(request, session_id)
    if getattr(request.state, "share_audience", "local") == "share" and session.summary.share_state != "shared_cloud":
        raise HTTPException(status_code=404, detail="session not found")
    return session


def _recorder_service(request: Request) -> RecorderService:
    service = getattr(request.app.state, "sets_recorder_service", None)
    if service is None:
        with _SERVICE_INIT_LOCK:
            service = getattr(request.app.state, "sets_recorder_service", None)
            if service is None:
                service = RecorderService()
                request.app.state.sets_recorder_service = service
    if not isinstance(service, RecorderService):
        raise TypeError("app.state.sets_recorder_service must be RecorderService")
    return service


def _validated_recorder_session_id(service: RecorderService, session_id: str) -> None:
    try:
        sets_paths.session_dir(session_id, root=service.sets_root)
    except sets_paths.SessionPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _hidden_stable_ids_for_request(request: Request) -> frozenset[str]:
    raw = getattr(request.app.state, "state_db_path", None)
    if raw is None:
        raise HTTPException(status_code=500, detail="state database not configured")
    try:
        return hidden_stable_ids_at(Path(raw))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=500, detail="state database not found") from exc
