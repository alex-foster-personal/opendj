"""Sharing, transition labels and recorded-audio routes."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi import Path as FPath
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import paths as sets_paths
from .api_deps import _hidden_stable_ids_for_request, _session_or_not_found, _sets_root, _share_visible_session
from .audio import PathTraversalError, resolve_segment_path
from .classify import CLASS_LIST, read_transitions
from .label import append_label
from .replay_share import PairingNotFound, ReplayShareError, build_replay_bundle, publish_bundle, session_pairings
from .sessions import Session
from .share import SetShareConfig, SetShareError, configured_share_base_url, publish_metadata_only, share_url

router = APIRouter()
_LOCALHOST_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


def _is_localhost(request: Request) -> bool:
    client_host = request.client.host if request.client else None
    return client_host in _LOCALHOST_HOSTS


class LabelRequest(BaseModel):
    """Body for the relabel endpoint."""

    cls: str = Field(alias="class", min_length=1, max_length=32)
    labeler: str = Field(default="web_ui", max_length=64)


class MetadataShareRequest(BaseModel):
    """Explicit acknowledgement that the resulting web view excludes audio."""

    confirm_metadata_only: Literal[True]


class MetadataShareResponse(BaseModel):
    """A browser URL for the non-audio set history presentation."""

    session_id: str
    share_state: Literal["shared_cloud"]
    share_url: str
    content: Literal["metadata_only"]


@router.get("/{session_id}/transitions")
async def api_transitions(request: Request, session_id: str) -> JSONResponse:
    _share_visible_session(request, session_id)
    rows = read_transitions(session_id, sets_root=_sets_root(request))
    return JSONResponse(rows)


def _metadata_share_base_url(request: Request) -> str:
    set_share_config = getattr(request.app.state, "set_share_config", None)
    share_config = getattr(request.app.state, "share_config", None)
    share_host = getattr(share_config, "host", None)
    share_auth = getattr(share_config, "auth", None)
    if not isinstance(share_host, str) or not isinstance(share_auth, str):
        raise SetShareError("share gate configuration is missing")
    return configured_share_base_url(
        set_share_config if isinstance(set_share_config, SetShareConfig) else None,
        share_host=share_host,
        share_auth=share_auth,
    )


def _metadata_share_response(request: Request, session: Session) -> MetadataShareResponse:
    if session.summary.share_state != "shared_cloud":
        raise HTTPException(
            status_code=409,
            detail="metadata sharing has not been enabled for this set",
        )
    try:
        base_url = _metadata_share_base_url(request)
    except SetShareError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return MetadataShareResponse(
        session_id=session.summary.session_id,
        share_state="shared_cloud",
        share_url=share_url(session.summary.session_id, base_url),
        content="metadata_only",
    )


@router.get("/{session_id}/share", response_model=MetadataShareResponse)
async def api_get_metadata_share(request: Request, session_id: str) -> MetadataShareResponse:
    """Get an existing metadata-only share link for a finalized published set."""
    return _metadata_share_response(request, _share_visible_session(request, session_id))


@router.post("/{session_id}/share", response_model=MetadataShareResponse)
async def api_publish_metadata_share(
    request: Request,
    session_id: str,
    body: MetadataShareRequest,
) -> MetadataShareResponse:
    """Publish timeline metadata after explicit acknowledgement, never MP3 audio."""
    del body
    if getattr(request.state, "share_audience", "local") == "share":
        raise HTTPException(status_code=403, detail="share audience cannot publish set metadata")
    session = _session_or_not_found(request, session_id)
    try:
        _metadata_share_base_url(request)
        publish_metadata_only(sets_paths.session_dir(session.summary.session_id, root=_sets_root(request)))
    except SetShareError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _metadata_share_response(request, _session_or_not_found(request, session_id))


@router.post("/{session_id}/transitions/{idx}/label")
async def api_relabel(
    request: Request,
    session_id: str,
    idx: int,
    body: LabelRequest,
) -> JSONResponse:
    _session_or_not_found(request, session_id)
    if body.cls not in CLASS_LIST:
        raise HTTPException(
            status_code=400,
            detail=f"class {body.cls!r} not in {list(CLASS_LIST)}",
        )
    try:
        append_label(
            session_id,
            idx,
            body.cls,
            labeler=body.labeler,
            sets_root=_sets_root(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse({"ok": True, "idx": idx, "class": body.cls})


@router.get("/{session_id}/audio/{segment}")
async def api_audio(
    request: Request,
    session_id: str,
    segment: str = FPath(
        ...,
        description="audio_<iso>.wav (odj-audio capture or master mix), audio_<iso>.flac or .aac (master mix) or audio_<iso>.mp3 (ffmpeg)",
    ),
) -> FileResponse:
    if getattr(request.state, "share_audience", "local") == "share":
        raise HTTPException(status_code=404, detail="segment not found")
    _share_visible_session(request, session_id)
    if not _is_localhost(request):
        raise HTTPException(
            status_code=403,
            detail="recorded audio is personal-review-only and unavailable to remote clients",
        )
    try:
        path = resolve_segment_path(session_id, segment, sets_root=_sets_root(request))
    except PathTraversalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not path.exists():
        raise HTTPException(status_code=404, detail="segment not found")
    media_type = sets_paths.SEGMENT_MEDIA_TYPES[path.suffix]
    return FileResponse(str(path), media_type=media_type, filename=segment)


class PairingRow(BaseModel):
    """One recorded transition a hosted replay can be cut around."""

    index: int
    label: str
    window_start_s: float
    window_end_s: float
    out_deck: int
    in_deck: int


class ReplayShareRequest(BaseModel):
    """Body for publishing a hosted replay; one pairing, a set-time window, or the whole set."""

    confirm_contains_audio: Literal[True] = Field(description="The page plays the recorded mix audio")
    pairing_index: int | None = Field(default=None, ge=0)
    start_s: float | None = Field(default=None, ge=0)
    end_s: float | None = Field(default=None, gt=0)


class ReplayShareResponse(BaseModel):
    """An unguessable static link that replays the mix with its controls."""

    session_id: str
    share_url: str
    title: str
    duration_s: float
    control_count: int
    content: Literal["mix_audio_and_controls"]


def _replay_session_id(request: Request, session_id: str) -> str:
    # A set still marked live (no manifest yet) is shareable: only the folder is required.
    try:
        sets_paths.session_dir(session_id, root=_sets_root(request))
    except sets_paths.SessionPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return session_id


@router.get("/{session_id}/pairings", response_model=list[PairingRow])
async def api_list_pairings(request: Request, session_id: str) -> list[PairingRow]:
    """Recorded transitions of a set, each a candidate hosted replay (agent parity for Share)."""
    if getattr(request.state, "share_audience", "local") == "share":
        raise HTTPException(status_code=404, detail="session not found")
    sid = _replay_session_id(request, session_id)
    try:
        pairings = session_pairings(sid, sets_root=_sets_root(request), hidden=_hidden_stable_ids_for_request(request))
    except ReplayShareError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return [
        PairingRow(
            index=p.index,
            label=p.label(),
            window_start_s=p.window_start_s,
            window_end_s=p.window_end_s,
            out_deck=p.out_play.deck,
            in_deck=p.in_play.deck,
        )
        for p in pairings
    ]


@router.post("/{session_id}/replay-share", response_model=ReplayShareResponse)
async def api_publish_replay_share(request: Request, session_id: str, body: ReplayShareRequest) -> ReplayShareResponse:
    """Build the replay bundle and publish it as a static Pages link (SETREC-13 watch mode)."""
    if getattr(request.state, "share_audience", "local") == "share" or not _is_localhost(request):
        raise HTTPException(status_code=403, detail="only the local app can publish a replay")
    sid = _replay_session_id(request, session_id)
    hidden = _hidden_stable_ids_for_request(request)
    sets_root = _sets_root(request)

    def _build_and_publish() -> ReplayShareResponse:
        with tempfile.TemporaryDirectory(prefix="odj-replay-bundle-") as tmp:
            bundle = build_replay_bundle(
                sid,
                Path(tmp),
                pairing_index=body.pairing_index,
                start_s=body.start_s,
                end_s=body.end_s,
                sets_root=sets_root,
                hidden=hidden,
            )
            url = publish_bundle(Path(tmp))
        return ReplayShareResponse(
            session_id=sid,
            share_url=url,
            title=bundle.title,
            duration_s=bundle.duration_s,
            control_count=bundle.control_count,
            content="mix_audio_and_controls",
        )

    try:
        return await run_in_threadpool(_build_and_publish)
    except PairingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ReplayShareError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


#: SETREC-17109: the live replay driver (/performance?replay=<session>) reads these two files.
REPLAY_LIVE_FLAG_ID = "sets.replay_live"
_REPLAY_LIVE_FILES: frozenset[str] = frozenset({"replay.json", "mix.m4a"})


def _replay_live_cache_dir(session_id: str) -> Path:
    """Regenerable whole-set bundle cache, outside the session folder so bundle hashes never see it."""
    return Path(tempfile.gettempdir()) / "odj-replay-live" / session_id


def _replay_live_fingerprint(session_dir: Path, hidden: frozenset[str]) -> str:
    """Changes whenever a session file or the hidden-track set changes, so a stale bundle is never served."""
    digest = hashlib.sha256(json.dumps(sorted(hidden)).encode())
    for path in sorted(p for p in session_dir.iterdir() if p.is_file()):
        st = path.stat()
        digest.update(f"{path.name}:{st.st_size}:{st.st_mtime_ns};".encode())
    return digest.hexdigest()[:16]


def _replay_live_bundle(session_id: str, sets_root: Path, hidden: frozenset[str]) -> Path:
    """The cached bundle for this exact session state, built into a temp dir and renamed into place."""
    root = _replay_live_cache_dir(session_id)
    out = root / _replay_live_fingerprint(sets_paths.session_dir(session_id, root=sets_root), hidden)
    if out.is_dir():
        return out
    root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="building-", dir=root))
    try:
        # Never leaves this machine, so no static-host size cap: a whole set may run for hours.
        build_replay_bundle(session_id, staging, sets_root=sets_root, hidden=hidden, max_asset_bytes=None)
        staging.rename(out)
    except OSError:
        if not out.is_dir():  # a concurrent build that won the rename is fine; anything else is not
            raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return out


@router.get("/{session_id}/replay-live/{name}", include_in_schema=False)
async def api_replay_live_file(request: Request, session_id: str, name: str) -> FileResponse:
    """Serve the whole-set replay bundle the live /performance replay driver plays (flag sets.replay_live)."""
    store = getattr(request.app.state, "feature_flags", None)
    if store is None:
        raise HTTPException(status_code=500, detail="no feature flag store is mounted; cannot read sets.replay_live")
    if not store.enabled(REPLAY_LIVE_FLAG_ID):
        raise HTTPException(status_code=404, detail=f"live replay is off (feature flag {REPLAY_LIVE_FLAG_ID})")
    if name not in _REPLAY_LIVE_FILES:
        raise HTTPException(status_code=404, detail=f"{name!r} is not a replay bundle file")
    if getattr(request.state, "share_audience", "local") == "share" or not _is_localhost(request):
        raise HTTPException(status_code=403, detail="the live replay plays recorded audio; local app only")
    sid = _replay_session_id(request, session_id)
    hidden = _hidden_stable_ids_for_request(request)
    try:
        out = await run_in_threadpool(_replay_live_bundle, sid, _sets_root(request), hidden)
    except ReplayShareError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    media_type = "application/json" if name == "replay.json" else "audio/mp4"
    return FileResponse(str(out / name), media_type=media_type, headers={"Cache-Control": "no-store"})


__all__ = [
    "REPLAY_LIVE_FLAG_ID",
    "LabelRequest",
    "MetadataShareRequest",
    "MetadataShareResponse",
    "PairingRow",
    "ReplayShareRequest",
    "ReplayShareResponse",
    "router",
]
