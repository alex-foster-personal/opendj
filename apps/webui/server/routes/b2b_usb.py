"""VUSB-01/02/03 virtual USB, the LENDER side: shares and the read-only export.

Local (this laptop's page and agents):

GET     /api/v1/b2b/usb/shares                   - playlists I lend, with names and counts
PUT     /api/v1/b2b/usb/shares/{playlist_id}     - lend a playlist (idempotent)
DELETE  /api/v1/b2b/usb/shares/{playlist_id}     - stop lending it

Peer-facing (the OTHER engine reaches these through the peer URL + token; the page never does):

GET       /api/v1/b2b/usb/export[?summary=1]           - lent playlists and their tracks
GET|HEAD  /api/v1/b2b/usb/export/tracks/{id}/audio     - the library's own audio route
GET       /api/v1/b2b/usb/export/tracks/{id}/anlz      - the library's own /anlz payload

Scope is the security boundary: the per-track routes answer 404 ``VUSB_NOT_SHARED`` for any
id outside a currently lent playlist (or a track this laptop loaded onto a shared booth deck
this epoch, B2BBOOTH-47), so a valid token cannot walk the library. Every route
answers 403 while ``link.tempo_sync`` is off. Shares live in
``<data_dir>/state/peer-usb-shares.json``, never in state.db. Spec:
private-path-redacted.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse

from apps.b2b_session import peer_usb
from apps.b2b_session.peer_usb import PeerUsbError
from apps.shared import runtime_policy

from .. import rb_vendor
from ..backend import NotFoundError, Playlist, StateBackend, Track
from ..deps import get_library_data_dir, get_read_state
from . import analysis as analysis_routes
from . import b2b_booth_transfer_hook, rb_assets, rb_assets_audio
from .b2b_peer import _machine_label
from .link_tempo import _refuse_when_off

router = APIRouter(prefix="/b2b/usb", tags=["link"])
MOUNT_UNDER_API_PREFIX = True


def _http(exc: PeerUsbError) -> HTTPException:
    status = {"VUSB_NOT_SHARED": 404, "VUSB_PLAYLIST_NOT_FOUND": 404, "VUSB_TRACK_ID_INVALID": 422}.get(exc.code, 500)
    return HTTPException(status_code=status, detail={"code": exc.code, "message": exc.message})


def _lender_refusal(exc: HTTPException) -> HTTPException:
    """A library refusal as the PEER sees it: its status and code, never its message.
    Those messages name this laptop's absolute file paths (its home directory) and its
    cloud setup, which must not cross the B2B link."""
    code = exc.detail.get("code") if isinstance(exc.detail, dict) else None
    return HTTPException(
        status_code=exc.status_code,
        detail={
            "code": code if isinstance(code, str) else "VUSB_LENDER_REFUSED",
            "message": "the lender cannot serve this track right now",
        },
    )


# ---------------------------------------------------------------- helpers


def _shared_playlists(backend: StateBackend, data_dir: Path) -> tuple[list[Playlist], list[str]]:
    """Lent playlists that still exist, and the ids of lent ones that were deleted since."""
    found: list[Playlist] = []
    missing: list[str] = []
    for share in peer_usb.read_shares(data_dir):
        try:
            found.append(backend.get_playlist(share.playlist_id))
        except NotFoundError:
            missing.append(share.playlist_id)
    return found, missing


def _require_shared(request: Request, backend: StateBackend, data_dir: Path, stable_id: str) -> None:
    """In a lent playlist, or loaded by THIS laptop onto a shared booth deck this epoch
    (B2BBOOTH-47: the partner's engine renders that deck too, so it may fetch the file)."""
    peer_usb.require_stable_id(stable_id)
    if b2b_booth_transfer_hook.lends(request, stable_id):
        return
    playlists, _ = _shared_playlists(backend, data_dir)
    if not any(stable_id in p.items for p in playlists):
        raise PeerUsbError("VUSB_NOT_SHARED", f"track {stable_id} is not in a lent playlist")


def _hashes(request: Request, stable_ids: Sequence[str]) -> dict[str, tuple[str | None, str | None]]:
    """``(content_hash, audio_hash)`` per id from state.db. No state.db means no hashes,
    which the export says honestly as nulls (the borrower then cannot verify or dedup)."""
    path = analysis_routes._analysis_db_path(request)
    if not path.exists() or not stable_ids:
        return {}
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(tracks)")}
        audio_col = "audio_hash" if "audio_hash" in columns else "NULL"
        marks = ",".join("?" * len(stable_ids))
        rows = conn.execute(
            # A tombstoned track (deleted_at set) lends no identity: the borrower must not
            # verify against, or dedup onto, a row this library has deleted.
            f"SELECT stable_id, content_hash, {audio_col} FROM tracks WHERE stable_id IN ({marks}) AND deleted_at IS NULL",
            list(stable_ids),
        ).fetchall()
    finally:
        conn.close()
    return {sid: (content, audio) for sid, content, audio in rows}


def _seconds(ms: int | None) -> float | None:
    return None if ms is None else ms / 1000.0


def _served(request: Request, stable_id: str, file_path: str | None) -> tuple[int | None, bool]:
    """``(size, is_row_file)`` of the file ``/export/.../audio`` will serve: the same
    ``resolve_playable_audio`` pick, for the same audience. No ``jobs_store``, so a listing
    never enqueues a hydration (a cloud-only track resolves as unavailable: size None)."""
    share = getattr(request.state, "share_audience", "local") == "share"
    try:
        picked = rb_vendor.resolve_playable_audio(stable_id, share=share)
    except HTTPException:
        return None, True
    is_row_file = file_path is not None and Path(file_path).resolve() == picked.path.resolve()
    return picked.path.stat().st_size, is_row_file


def _revision(playlists: list[Playlist], lent: dict[str, list[str]]) -> str:
    """A digest of what is lent (playlist ids, names, members in order): any lend, unlend,
    rename or membership change moves it, so a borrower's open tree knows to re-read."""
    shape = [[p.playlist_id, p.name, lent[p.playlist_id]] for p in playlists]
    return hashlib.sha256(json.dumps(shape, separators=(",", ":")).encode()).hexdigest()[:16]


def _export_row(
    sid: str, track: Track, hashes: tuple[str | None, str | None], served: tuple[int | None, bool]
) -> dict[str, Any]:
    """One lent track's export row. Its hashes describe ``tracks.file_path``: when another
    copy is served they are withheld (unverifiable beats a false mismatch), never guessed."""
    size, is_row_file = served
    return {
        "stable_id": sid,
        "title": track.title,
        "artist": track.artist,
        "album": track.album,
        "genre": track.genre,
        "key": track.key,
        "bpm": track.bpm,
        "duration_s": _seconds(track.duration_ms),
        "rating": track.rating,
        "content_hash": hashes[0] if is_row_file else None,
        "audio_hash": hashes[1] if is_row_file else None,
        "size_bytes": size,
    }


def _lent_members(playlists: list[Playlist]) -> tuple[dict[str, list[str]], list[str]]:
    """Each lent playlist's members, and every lent track once in order. Members whose ids
    cannot travel (a spotify-pending:<sha1> row) are left out of the tracks, the memberships
    AND the counts alike, so the rest of the stick still opens."""
    lent = {p.playlist_id: [sid for sid in p.items if peer_usb.is_lendable_stable_id(sid)] for p in playlists}
    return lent, list(dict.fromkeys(sid for p in playlists for sid in lent[p.playlist_id]))


def build_export(request: Request, backend: StateBackend, data_dir: Path, *, summary: bool) -> dict[str, Any]:
    label = _machine_label(request.app.state)
    playlists, _missing = _shared_playlists(backend, data_dir)
    lent, order = _lent_members(playlists)
    head = {
        "lender_id": peer_usb.lender_id(data_dir),
        "name": label,
        "counts": {"playlists": len(playlists), "tracks": len(order)},
        "revision": _revision(playlists, lent),
    }
    if summary:
        return head
    tracks = backend.get_tracks_bulk(order)
    dangling = [sid for sid in order if sid not in tracks]
    if dangling:
        raise HTTPException(
            status_code=500,
            detail={
                "code": "PLAYLIST_MEMBER_MISSING",
                "message": f"a lent playlist references {len(dangling)} ids with no track row (first: {dangling[:5]})",
            },
        )
    hashes = _hashes(request, order)
    paths = backend.get_file_paths_bulk(order)
    served = {sid: _served(request, sid, paths.get(sid)) for sid in order}
    return {
        **head,
        "playlists": [
            {"playlist_id": p.playlist_id, "name": p.name, "track_ids": lent[p.playlist_id]} for p in playlists
        ],
        "tracks": [_export_row(sid, tracks[sid], hashes.get(sid, (None, None)), served[sid]) for sid in order],
    }


# ---------------------------------------------------------------- shares (local)


def _shares_out(request: Request, backend: StateBackend, data_dir: Path) -> dict[str, Any]:
    out = []
    for share in peer_usb.read_shares(data_dir):
        try:
            playlist = backend.get_playlist(share.playlist_id)
        except NotFoundError:
            name, count, missing = None, 0, True
        else:
            name, count, missing = playlist.name, len(playlist.items), False
        out.append(
            {
                "playlist_id": share.playlist_id,
                "name": name,
                "track_count": count,
                "shared_at": share.shared_at,
                "missing": missing,
            }
        )
    label = _machine_label(request.app.state)
    return {"lender_id": peer_usb.lender_id(data_dir), "name": label, "shares": out}


@router.get("/shares")
def api_vusb_shares(
    request: Request,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008
    data_dir: Path = Depends(get_library_data_dir),  # noqa: B008
) -> dict[str, Any]:
    """The playlists this laptop lends; ``missing`` marks one deleted since it was lent."""
    _refuse_when_off(request)
    return _shares_out(request, backend, data_dir)


@router.put("/shares/{playlist_id}")
def api_vusb_share(
    playlist_id: str,
    request: Request,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008
    data_dir: Path = Depends(get_library_data_dir),  # noqa: B008
) -> dict[str, Any]:
    """Lend a playlist to the B2B peer. 404 when no such playlist exists."""
    _refuse_when_off(request)
    try:
        backend.get_playlist(playlist_id)
    except NotFoundError as exc:
        raise _http(PeerUsbError("VUSB_PLAYLIST_NOT_FOUND", f"no playlist {playlist_id}")) from exc
    peer_usb.add_share(data_dir, playlist_id)
    return _shares_out(request, backend, data_dir)


@router.delete("/shares/{playlist_id}")
def api_vusb_unshare(
    playlist_id: str,
    request: Request,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008
    data_dir: Path = Depends(get_library_data_dir),  # noqa: B008
) -> dict[str, Any]:
    _refuse_when_off(request)
    try:
        peer_usb.remove_share(data_dir, playlist_id)
    except PeerUsbError as exc:
        raise _http(exc) from exc
    return _shares_out(request, backend, data_dir)


# ---------------------------------------------------------------- export (peer-facing)


@router.get("/export")
def api_vusb_export(
    request: Request,
    summary: int = Query(0, ge=0, le=1),
    backend: StateBackend = Depends(get_read_state),  # noqa: B008
    data_dir: Path = Depends(get_library_data_dir),  # noqa: B008
) -> dict[str, Any]:
    """Lent playlists and their tracks; ``summary=1`` is the header and counts only."""
    _refuse_when_off(request)
    return build_export(request, backend, data_dir, summary=bool(summary))


# Separate GET and HEAD operations, each with its own operation id (one api_route with
# both methods emits a duplicate operationId, which breaks the generated api-types.ts).
@router.get(
    "/export/tracks/{stable_id}/audio",
    response_class=FileResponse,
    operation_id="get_api_vusb_export_audio_api_v1_b2b_usb_export_tracks__stable_id__audio_get",
)
@router.head(
    "/export/tracks/{stable_id}/audio",
    response_class=FileResponse,
    operation_id="head_api_vusb_export_audio_api_v1_b2b_usb_export_tracks__stable_id__audio_head",
)
def api_vusb_export_audio(
    stable_id: str,
    request: Request,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008
    data_dir: Path = Depends(get_library_data_dir),  # noqa: B008
) -> FileResponse:
    """A lent track's audio through the library's own route (same file, Range/206)."""
    _refuse_when_off(request)
    try:
        _require_shared(request, backend, data_dir, stable_id)
    except PeerUsbError as exc:
        raise _http(exc) from exc
    try:
        return rb_assets_audio.get_track_audio(stable_id, request, backend)
    except HTTPException as exc:
        raise _lender_refusal(exc) from exc


@router.get("/export/tracks/{stable_id}/anlz")
def api_vusb_export_anlz(
    stable_id: str,
    request: Request,
    points: int = Query(
        runtime_policy.ANLZ_POINTS_DEFAULT, ge=runtime_policy.ANLZ_POINTS_MIN, le=runtime_policy.ANLZ_POINTS_MAX
    ),
    backend: StateBackend = Depends(get_read_state),  # noqa: B008
    data_dir: Path = Depends(get_library_data_dir),  # noqa: B008
) -> Response:
    """A lent track's analysis: the library's own ``/anlz`` payload, verbatim."""
    _refuse_when_off(request)
    try:
        _require_shared(request, backend, data_dir, stable_id)
    except PeerUsbError as exc:
        raise _http(exc) from exc
    try:
        return rb_assets.get_track_anlz(request, stable_id, points=points, _backend=backend)
    except HTTPException as exc:
        raise _lender_refusal(exc) from exc
