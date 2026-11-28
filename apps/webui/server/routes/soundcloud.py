"""SoundCloud HTTP surface (SC-16793, spec ``private-path-redacted``).

    GET  /api/v1/soundcloud/status                    -> configured, missing names, signed in, as whom
    PUT  /api/v1/soundcloud/app       {client_id, redirect_uri, client_secret?}
    POST /api/v1/soundcloud/sign-in   {open_browser}  -> {authorize_url, opened}
    GET  /api/v1/soundcloud/oauth/callback?code&state -> small HTML page; tokens to the Keychain
    POST /api/v1/soundcloud/sign-out
    GET  /api/v1/soundcloud/tracks?limit&next_href    -> the user's own tracks (links, play counts)
    POST /api/v1/soundcloud/uploads   SoundcloudUploadIn -> 202, one upload of a recorded set
    GET  /api/v1/soundcloud/uploads[/{upload_id}]     -> progress, permalink or SoundCloud's reason

The SoundCloud tab, OJ's ``soundcloud_*`` tools and ``opendj api`` all call these,
so there is one implementation. Nothing here answers a secret.

-Claude
"""

from __future__ import annotations

import html
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from apps.sets import paths as sets_paths
from apps.sets.join_recording import ensure_joined_recording
from apps.sets.manifest import read_manifest
from apps.sets.soundcloud_export import SessionNotFound, build_soundcloud_export
from apps.shared import paths
from apps.shared.state.tracklist_hidden import hidden_stable_ids_at
from apps.soundcloud.contract import (
    UPLOAD_RIGHTS_REMINDER,
    SoundcloudStatus,
    SoundcloudTracksOut,
    SoundcloudUploadIn,
    SoundcloudUploadOut,
)
from apps.soundcloud.http import (
    SETTINGS_FILENAME,
    KeychainStore,
    NotConfigured,
    NotSignedIn,
    SettingsFile,
    SoundcloudError,
    SoundcloudService,
    StoreError,
    UploadFields,
    UploadJob,
)

router = APIRouter(prefix="/soundcloud", tags=["soundcloud"])
MOUNT_UNDER_API_PREFIX = True

SERVICE_STATE_ATTR = "soundcloud_service"
CALLBACK_PATH = "/api/v1/soundcloud/oauth/callback"
MAX_TRACKS_LIMIT = 200
#: Statuses that mean the same thing to our caller as to us (bad input, rate limit).
PASSED_THROUGH: frozenset[int] = frozenset({400, 409, 422, 429})


# ----- helpers ------------------------------------------------------------
def service_for(request: Request) -> SoundcloudService:
    service = getattr(request.app.state, SERVICE_STATE_ATTR, None)
    if service is None:
        service = SoundcloudService(SettingsFile(paths.STATE_DIR / SETTINGS_FILENAME), KeychainStore())
        setattr(request.app.state, SERVICE_STATE_ATTR, service)
    if not isinstance(service, SoundcloudService):
        raise TypeError(f"app.state.{SERVICE_STATE_ATTR} must be a SoundcloudService")
    return service


def _http_error(exc: SoundcloudError | StoreError) -> HTTPException:
    """Ours keep their meaning (401 sign in, 503 set up); SoundCloud's own refusals are 502 with its reason."""
    if isinstance(exc, StoreError):
        return HTTPException(status_code=500, detail=str(exc))
    if isinstance(exc, NotSignedIn):
        return HTTPException(status_code=401, detail=str(exc))
    if isinstance(exc, NotConfigured):
        return HTTPException(status_code=503, detail=str(exc))
    if exc.status is not None and exc.status in PASSED_THROUGH:
        return HTTPException(status_code=exc.status, detail=str(exc))
    return HTTPException(status_code=502, detail=str(exc))


def _sets_root(request: Request) -> Path | None:
    root = getattr(request.app.state, "sets_root", None)
    return root if isinstance(root, Path) else None


def _hidden_ids(request: Request) -> frozenset[str]:
    raw = getattr(request.app.state, "state_db_path", None)
    if raw is None:
        raise HTTPException(status_code=500, detail="state database not configured")
    return hidden_stable_ids_at(Path(raw))


def _check_redirect_reaches_this_engine(request: Request, redirect_uri: str | None) -> None:
    """A loopback redirect must land on this engine's callback, or the code is lost."""
    if redirect_uri is None:
        return
    target = urlsplit(redirect_uri)
    if target.hostname not in ("127.0.0.1", "localhost"):
        return
    here = request.url
    if target.port != here.port or target.path != CALLBACK_PATH:
        raise HTTPException(
            status_code=409,
            detail=(
                f"redirect_uri {redirect_uri} does not reach this engine ({here.scheme}://{here.hostname}:{here.port}"
                f"{CALLBACK_PATH}); register that exact URI on https://soundcloud.com/you/apps and PUT it to /app"
            ),
        )


def default_title(started_at: str) -> str:
    """``Live set, Mon 23 Nov 2026`` from a session's ISO start."""
    when = datetime.fromisoformat(started_at)
    return f"Live set, {when:%a} {when.day} {when:%b %Y}"


def _description(intro: str | None, tracklist: str) -> str:
    parts = [intro.strip()] if intro and intro.strip() else []
    if tracklist:
        parts.append("Tracklist:\n" + tracklist.rstrip("\n"))
    return "\n\n".join(parts)


# ----- models -------------------------------------------------------------
class AppIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_id: str = Field(min_length=1, max_length=200)
    redirect_uri: str = Field(min_length=1, max_length=500)
    client_secret: str | None = Field(default=None, min_length=1, max_length=500, repr=False)


class SignInIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    open_browser: bool = False


class SignInOut(BaseModel):
    authorize_url: str
    opened: bool


# ----- routes ---------------------------------------------------------------
@router.get("/status", response_model=SoundcloudStatus)
def soundcloud_status(request: Request) -> SoundcloudStatus:
    try:
        return service_for(request).status()
    except (SoundcloudError, StoreError) as exc:
        raise _http_error(exc) from exc


@router.put("/app", response_model=SoundcloudStatus)
def soundcloud_set_app(request: Request, body: AppIn) -> SoundcloudStatus:
    service = service_for(request)
    try:
        service.set_app(client_id=body.client_id, redirect_uri=body.redirect_uri, client_secret=body.client_secret)
        return service.status()
    except (SoundcloudError, StoreError) as exc:
        raise _http_error(exc) from exc


@router.post("/sign-in", response_model=SignInOut)
def soundcloud_sign_in(request: Request, body: SignInIn | None = None) -> SignInOut:
    service = service_for(request)
    try:
        _check_redirect_reaches_this_engine(request, service.app().redirect_uri)
        url = service.start_sign_in()
    except (SoundcloudError, StoreError) as exc:
        raise _http_error(exc) from exc
    opened = bool(body and body.open_browser) and webbrowser.open(url)
    return SignInOut(authorize_url=url, opened=opened)


@router.get("/oauth/callback", response_class=HTMLResponse)
def soundcloud_oauth_callback(
    request: Request, code: str | None = None, state: str | None = None, error: str | None = None
) -> HTMLResponse:
    if error is not None or code is None or state is None:
        reason = error or "SoundCloud sent no code"
        return HTMLResponse(f"<h1>SoundCloud sign-in failed</h1><p>{html.escape(reason)}</p>", status_code=400)
    try:
        current = service_for(request).finish_sign_in(code=code, state=state)
    except (SoundcloudError, StoreError) as exc:
        return HTMLResponse(f"<h1>SoundCloud sign-in failed</h1><p>{html.escape(str(exc))}</p>", status_code=400)
    who = html.escape(current.username or "your account")
    return HTMLResponse(
        f"<h1>Signed in to SoundCloud as {who}</h1><p>You can close this tab and go back to Open DJ.</p>"
    )


@router.post("/sign-out", response_model=SoundcloudStatus)
def soundcloud_sign_out(request: Request) -> SoundcloudStatus:
    try:
        return service_for(request).sign_out()
    except (SoundcloudError, StoreError) as exc:
        raise _http_error(exc) from exc


@router.get("/tracks", response_model=SoundcloudTracksOut)
async def soundcloud_tracks(
    request: Request,
    limit: int = Query(50, ge=1, le=MAX_TRACKS_LIMIT),
    next_href: str | None = Query(None, max_length=2000),
) -> SoundcloudTracksOut:
    service = service_for(request)
    try:
        return await run_in_threadpool(service.list_tracks, limit=limit, next_href=next_href)
    except (SoundcloudError, StoreError) as exc:
        raise _http_error(exc) from exc


@dataclass(frozen=True)
class PreparedSetUpload:
    """A recorded set ready to publish: where its audio comes from and what SoundCloud is told."""

    session_path: Path
    started: datetime
    fields: UploadFields
    artwork: Path | None

    def join_audio(self, session_id: str) -> Path:
        return ensure_joined_recording(self.session_path, session_id, self.started)


def prepare_set_upload(request: Request, body: SoundcloudUploadIn) -> PreparedSetUpload:
    """Check the rights flag, the session and the artwork, and build the title and tracklist description.

    Shared by the API upload and the browser path, so both publish the same thing.
    """
    if not body.acknowledge_rights:
        raise HTTPException(status_code=400, detail=UPLOAD_RIGHTS_REMINDER)
    sets_root = _sets_root(request)
    try:
        session_path = sets_paths.session_dir(body.session_id, root=sets_root)
        export = build_soundcloud_export(body.session_id, sets_root=sets_root, hidden_stable_ids=_hidden_ids(request))
        manifest = read_manifest(session_path)
    except sets_paths.SessionPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (SessionNotFound, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail="session not found") from exc
    artwork: Path | None = None
    if body.artwork_path is not None:
        artwork = Path(body.artwork_path)
        if not artwork.is_absolute() or not artwork.is_file():
            raise HTTPException(status_code=422, detail=f"artwork_path must be an existing absolute file: {artwork}")
    return PreparedSetUpload(
        session_path=session_path,
        started=datetime.fromisoformat(manifest.started_at),
        fields=UploadFields(
            title=body.title or default_title(manifest.started_at),
            description=_description(body.description_intro, export.comment),
            tags=tuple(body.tags),
            genre=body.genre,
            sharing=body.sharing,
        ),
        artwork=artwork,
    )


@router.post("/uploads", response_model=SoundcloudUploadOut, status_code=status.HTTP_202_ACCEPTED)
def soundcloud_upload(request: Request, body: SoundcloudUploadIn) -> SoundcloudUploadOut:
    prepared = prepare_set_upload(request, body)
    job = UploadJob(
        session_id=body.session_id,
        resolve_audio=lambda: prepared.join_audio(body.session_id),
        fields=prepared.fields,
        artwork=prepared.artwork,
    )
    try:
        return service_for(request).start_upload(job)
    except (SoundcloudError, StoreError) as exc:
        raise _http_error(exc) from exc


@router.get("/uploads", response_model=list[SoundcloudUploadOut])
def soundcloud_uploads(request: Request) -> list[SoundcloudUploadOut]:
    return service_for(request).uploads()


@router.get("/uploads/{upload_id}", response_model=SoundcloudUploadOut)
def soundcloud_upload_status(request: Request, upload_id: str) -> SoundcloudUploadOut:
    current = service_for(request).upload_status(upload_id)
    if current is None:
        raise HTTPException(status_code=404, detail="unknown upload")
    return current
