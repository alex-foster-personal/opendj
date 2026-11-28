"""VUSB-04..07 virtual USB, the BORROWER side: the peer's lent playlists as a stick.

GET       /api/v1/b2b/usb/volumes                        - the peer's virtual stick (0 or 1)
GET       /api/v1/b2b/usb/volumes/{volume_id}/library    - UsbStickLibraryOut shape
GET       /api/v1/b2b/usb/tracks/{id}                    - TrackOut, so the deck loads it unchanged
GET|HEAD  /api/v1/b2b/usb/tracks/{id}/audio              - cached (or own-library dedup) file, Range/206
GET       /api/v1/b2b/usb/tracks/{id}/anlz               - the lender's own /anlz payload, cached
GET       /api/v1/b2b/usb/tracks/{id}/hot-cues           - eight read-only slots from those cues
GET       /api/v1/b2b/usb/tracks/{id}/artwork            - 404: artwork is not lent in v0
POST      /api/v1/b2b/usb/tracks/{id}/fetch              - pre-cache audio, track row and anlz
GET|DELETE /api/v1/b2b/usb/cache                         - cache status / clear it

Ids: volume ``peer:<lender_id>``, track ``usb-peer-<lender_id>-<lender_stable_id>``, so
``track-source.ts`` sends every per-track request here and the stick browser does the rest.
The lender is reached server-side through the PEER-decks peer URL and token (LINK-25).

A cached track never needs the peer: its row, audio and anlz come from
``<data_dir>/state/peer-usb-cache``, or ``<data_dir>/state/booth-cache`` for a track a
committed shared-booth load received (B2BBOOTH-45: same ids, deleted after the set). With the peer gone the library is served from the last
export seen, with only cached tracks present. Nothing is written to state.db (VUSB-04).
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from starlette.types import Receive, Scope, Send

from apps.b2b_session import booth_transfer, peer_usb
from apps.b2b_session import peer_usb_cache as cache
from apps.b2b_session.peer_usb import PeerUsbError
from apps.shared import runtime_policy
from apps.shared.state import locations as track_locations

from .. import rb_vendor
from ..deps import get_library_data_dir
from ..models import TrackOut
from . import analysis as analysis_routes
from .b2b_peer import PEER_URL_ENV, _peer_config
from .link_tempo import _refuse_when_off
from .rb_hot_cues import HotCueSlotOut
from .usb_tracks import _hot_cue_slots

router = APIRouter(prefix="/b2b/usb", tags=["link"])
MOUNT_UNDER_API_PREFIX = True
log = logging.getLogger(__name__)

EXPORT_TIMEOUT_S = 5.0
ANLZ_TIMEOUT_S = 15.0
_EXPORT_FILE = "export.json"
_STATUS = {
    "no_peer_url": 409,
    "VUSB_PEER_CHANGED": 409,
    "VUSB_VOLUME_ID_INVALID": 422,
    "VUSB_TRACK_ID_INVALID": 422,
    "VUSB_NOT_SHARED": 404,
    "VUSB_NO_ARTWORK": 404,
    "VUSB_PEER_UNREACHABLE": 502,
    "peer_unreachable": 502,
    "peer_refused": 502,
    "VUSB_PEER_ERROR": 502,
    "VUSB_EXPORT_MALFORMED": 502,
    "VUSB_HASH_MISMATCH": 502,
    "VUSB_CACHE_WRITE_FAILED": 507,
    "VUSB_DOWNLOAD_IN_PROGRESS": 503,
    "VUSB_FILE_TOO_LARGE": 502,
    "VUSB_NOT_CACHED": 404,
    "VUSB_NOT_AUDIO": 502,
    "VUSB_CACHE_FULL": 507,
    "VUSB_CACHE_IN_USE": 503,
    "VUSB_CACHE_ROOT_SYMLINK": 500,
}
#: Peer answers that mean "the lender's engine is not there", not "the lender refused".
_UNAVAILABLE = frozenset({502, 503, 504})
#: Ceiling on any JSON body from the peer (export or anlz); a bigger one is refused, not buffered.
PEER_JSON_MAX_BYTES = 32 * 1024**2
#: A whole JSON answer must arrive within this many per-read timeouts.
PEER_JSON_DEADLINE_READS = 4
#: The ``points`` variants of a lender's anlz this engine reads (deck/waveform default and
#: the hot-cue read) are cached; any other variant is served live and not kept, so one
#: entry holds at most two analysis payloads however many variants a caller asks for.
CACHED_ANLZ_POINTS = frozenset({runtime_policy.ANLZ_POINTS_DEFAULT, runtime_policy.ANLZ_POINTS_MIN})


@contextmanager
def _typed() -> Iterator[None]:
    try:
        yield
    except PeerUsbError as exc:
        raise HTTPException(
            status_code=_STATUS.get(exc.code, 500), detail={"code": exc.code, "message": exc.message}
        ) from exc


class _LeasedFileResponse(FileResponse):
    """A cached file served under a cache lease, released when the response ends however it
    ends (sent, client gone, a 416), so eviction or a clear never deletes it mid-stream."""

    def __init__(self, path: Path, *, release: Callable[[], None], **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._release = release

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._release()


# ---------------------------------------------------------------- the peer


def _peer(request: Request) -> tuple[str, dict[str, str]]:
    url, token, _source = _peer_config(request)
    if url is None:
        raise PeerUsbError("no_peer_url", f"No peer configured: set {PEER_URL_ENV} or PUT /api/v1/b2b/peer")
    return url, {"Authorization": f"Bearer {token}"} if token else {}


def _peer_json(
    request: Request, path: str, timeout: float, endpoint: tuple[str, dict[str, str]] | None = None
) -> dict[str, Any]:
    """A JSON answer from the peer: from ``endpoint`` when given (one already checked), else
    the peer configured now."""
    url, headers = endpoint if endpoint is not None else _peer(request)
    try:
        # ``timeout`` is per read; this is the whole-answer deadline, so a peer dripping a
        # byte under each read timeout cannot pin a worker.
        deadline = perf_counter() + timeout * PEER_JSON_DEADLINE_READS
        with httpx.stream("GET", f"{url}{path}", headers=headers, timeout=timeout) as response:
            body = bytearray()
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > PEER_JSON_MAX_BYTES:
                    raise PeerUsbError(
                        "VUSB_EXPORT_MALFORMED", f"Peer {url} sent over {PEER_JSON_MAX_BYTES} bytes for {path}"
                    )
                if perf_counter() > deadline:
                    raise PeerUsbError(
                        "peer_unreachable",
                        f"Peer {url} took over {timeout * PEER_JSON_DEADLINE_READS:.0f} s to answer {path}",
                    )
    except httpx.HTTPError as exc:
        raise PeerUsbError("peer_unreachable", f"Peer {url} is unreachable: {type(exc).__name__}: {exc}") from exc
    text = body.decode("utf-8", errors="replace")
    if response.status_code in (401, 403):
        raise PeerUsbError("peer_refused", f"Peer {url} refused ({response.status_code}): {text[:300]}")
    if response.status_code == 404:
        raise PeerUsbError("VUSB_NOT_SHARED", f"Peer {url} does not lend that: {text[:300]}")
    if response.status_code in _UNAVAILABLE:
        # The peer's LAN door answered but its engine is not there (listener/door 502, or a
        # 503/504 on the way): an availability failure, like a refused connection.
        raise PeerUsbError(
            "peer_unreachable", f"Peer {url} is up but its engine is not ({response.status_code}): {text[:300]}"
        )
    if response.status_code != 200:
        raise PeerUsbError("VUSB_PEER_ERROR", f"Peer {url} answered {response.status_code}: {text[:300]}")
    try:
        doc = json.loads(body.decode("utf-8"))  # strict: invalid UTF-8 is refused, never repaired
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PeerUsbError(
            "VUSB_EXPORT_MALFORMED", f"Peer {url} sent a body that is not UTF-8 JSON: {type(exc).__name__}"
        ) from exc
    if not isinstance(doc, dict):
        raise PeerUsbError("VUSB_EXPORT_MALFORMED", f"Peer {url} sent {type(doc).__name__}, not an object")
    return doc


def _root(data_dir: Path) -> Path:
    return cache.cache_root(data_dir)


def _track_root(data_dir: Path, lender_id: str, stable_id: str) -> Path:
    """The cache holding one borrowed track: the BOOTH cache when a committed booth load
    received it (B2BBOOTH-45, deleted after the set), else the borrowed-USB cache."""
    return (
        booth_transfer.booth_root(data_dir)
        if booth_transfer.booth_entry(data_dir, lender_id, stable_id)
        else _root(data_dir)
    )


def _export(request: Request, data_dir: Path, lender_id: str) -> tuple[dict[str, Any], bool]:
    """``(export, live)``: the peer's export, or the last one seen when it is unreachable.
    Only availability failures fall back; a peer that answers with an error (422, 429, 500)
    surfaces it rather than being shown as an offline library."""
    saved = _root(data_dir) / lender_id / _EXPORT_FILE
    try:
        export = _peer_json(request, "/api/v1/b2b/usb/export", EXPORT_TIMEOUT_S)
    except PeerUsbError as exc:
        offline = cache.read_json(saved) if exc.code == "peer_unreachable" else None
        if offline is None:
            raise
        return offline, False
    if export.get("lender_id") != lender_id:
        raise PeerUsbError(
            "VUSB_PEER_CHANGED",
            f"the peer is now lender {export.get('lender_id')}, not {lender_id}: reopen the Peer row",
        )
    # Whole-document validation BEFORE the save: a malformed live export is refused and the
    # last good one stays on disk for the next outage.
    peer_usb.validate_export(export)
    cache.write_json_capped(_root(data_dir), saved, export)
    return export, True


def _track_row(request: Request, data_dir: Path, lender_id: str, stable_id: str) -> dict[str, Any]:
    """The lender's export row for one track, from the cache first (works with the peer gone)."""
    root = _track_root(data_dir, lender_id, stable_id)
    entry = cache.entry_dir(root, lender_id, stable_id)
    cached = cache.read_json(entry / "track.json")
    if cached is not None:
        try:
            # Same contract as a live row: a stale or hand-edited row missing its hashes
            # must never turn verification and dedup off; it is dropped and re-read.
            return peer_usb.validate_track_row(cached, f"cached {entry.name}/track.json")
        except PeerUsbError as exc:
            log.warning("virtual usb: dropping an invalid cached row (%s)", exc.message)
            (entry / "track.json").unlink(missing_ok=True)
    export, _live = _export(request, data_dir, lender_id)
    row = peer_usb.export_track(export, stable_id)
    cache.write_json_capped(root, entry / "track.json", row)
    return row


def _owned_hashes(request: Request) -> dict[str, list[str]]:
    """Every content/audio hash in the borrower's own library -> EVERY stable id holding it
    (dedup tries each: the first may be offline while a second copy plays)."""
    path = analysis_routes._analysis_db_path(request)
    if not path.exists():
        return {}
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(tracks)")}
        hash_cols = [c for c in ("content_hash", "audio_hash") if c in columns]
        owned: dict[str, list[str]] = {}
        for col in hash_cols:
            for sid, value in conn.execute(
                f"SELECT stable_id, {col} FROM tracks WHERE {col} IS NOT NULL AND deleted_at IS NULL"
            ):
                owned.setdefault(peer_usb.normalize_hash(value), []).append(sid)
    finally:
        conn.close()
    return owned


def _row_hashes(row: dict[str, Any]) -> list[str]:
    return [h for h in (row.get("content_hash"), row.get("audio_hash")) if isinstance(h, str) and h]


# ---------------------------------------------------------------- volumes and library


def _verified_peer(request: Request, lender_id: str) -> tuple[str, dict[str, str]]:
    """The peer's (url, headers) once its summary names ``lender_id``. Every new transfer
    goes through this: a cached row of lender A never fetches bytes from lender B."""
    # One endpoint, read once: the transfer goes to the very URL and token whose summary was
    # checked, even if the peer setting changes in between.
    endpoint = _peer(request)
    current, _head = _peer_head(request, endpoint)
    if current != lender_id:
        raise PeerUsbError(
            "VUSB_PEER_CHANGED", f"the peer is now lender {current}, not {lender_id}: reopen the Peer row"
        )
    return endpoint


def _peer_head(request: Request, endpoint: tuple[str, dict[str, str]] | None = None) -> tuple[str, dict[str, Any]]:
    head = _peer_json(request, "/api/v1/b2b/usb/export?summary=1", EXPORT_TIMEOUT_S, endpoint)
    lender_id = head.get("lender_id")
    if not isinstance(lender_id, str):
        raise PeerUsbError("VUSB_EXPORT_MALFORMED", "the peer's export has no lender_id")
    peer_usb.validate_export_summary(head)
    return peer_usb.lender_id_from_volume_id(peer_usb.peer_volume_id(lender_id)), head


def _volume(lender_id: str, head: dict[str, Any]) -> dict[str, Any]:
    counts = head["counts"]
    return {
        "id": peer_usb.peer_volume_id(lender_id),
        "name": head["name"],
        "lender_id": lender_id,
        "present": True,
        "playlists": counts["playlists"],
        "tracks": counts["tracks"],
        "revision": head["revision"],
    }


def _last_export_seen(data_dir: Path) -> tuple[str, dict[str, Any]] | None:
    """The most recently saved lender export (the last peer seen live), or None."""
    cache.require_real_root(_root(data_dir))
    saved = sorted(_root(data_dir).glob("*/" + _EXPORT_FILE), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in saved:
        export = cache.read_json(path)
        if export is not None and export.get("lender_id") == path.parent.name:
            peer_usb.validate_export(export)
            return path.parent.name, export
    return None


@router.get("/volumes")
def api_vusb_volumes(request: Request, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    """The peer's virtual stick, or none with the reason (no peer, unreachable, refused).
    With the peer unreachable, the stick of the last export seen stays listed (``reason``
    says why it is offline), so its cached tracks can still be browsed and loaded."""
    _refuse_when_off(request)
    try:
        lender_id, head = _peer_head(request)
    except PeerUsbError as exc:
        last = _last_export_seen(data_dir) if exc.code == "peer_unreachable" else None
        if last is None:
            return {"volumes": [], "reason": exc.code, "message": exc.message}
        return {
            "volumes": [_volume(*last)],
            "reason": exc.code,
            "message": f"{exc.message}; showing the last playlists it lent",
        }
    return {"volumes": [_volume(lender_id, head)], "reason": None, "message": None}


@router.get("/volumes/{volume_id}/library")
def api_vusb_library(
    volume_id: str, request: Request, data_dir: Path = Depends(get_library_data_dir)
) -> dict[str, Any]:  # noqa: B008
    """The peer's lent playlists in the stick library shape. With the peer gone, the last
    export seen, where only already-cached tracks are present (the rest gray as absent)."""
    _refuse_when_off(request)
    started = perf_counter()
    with _typed():
        lender_id = peer_usb.lender_id_from_volume_id(volume_id)
        export, live = _export(request, data_dir, lender_id)
        doc = peer_usb.stick_library_from_export(export, in_library=set(_owned_hashes(request)), read_ms=0.0)
    if not live:
        root = _root(data_dir)
        rows = {
            row["stable_id"]: row for row in (peer_usb.validate_track_row(t, "saved export") for t in export["tracks"])
        }
        owned = _owned_hashes(request)
        for track in doc["tracks"]:
            _lender, sid = peer_usb.parse_peer_track_id(track["id"])
            # Present with the peer gone only when a load can complete without it: the
            # lender's analysis is cached AND there is audio (a cached copy, or the
            # borrower's own playable copy of the same file, which dedup plays).
            entry = cache.entry_dir(root, lender_id, sid)
            analysis = (entry / f"anlz-{runtime_policy.ANLZ_POINTS_DEFAULT}.json").exists()
            track["file_present"] = analysis and (
                cache.cached_audio(entry) is not None or _owned_playable(owned, rows[sid]) is not None
            )
    doc["peer_reachable"] = live
    doc["read_ms"] = (perf_counter() - started) * 1000.0
    return doc


# ---------------------------------------------------------------- one track


@router.get("/tracks/{track_id}", response_model=TrackOut)
def api_vusb_track(
    track_id: str, request: Request, response: Response, data_dir: Path = Depends(get_library_data_dir)
) -> TrackOut:  # noqa: B008
    """The library's TrackOut for a borrowed track: the lender's key and BPM, read only."""
    _refuse_when_off(request)
    with _typed():
        lender_id, stable_id = peer_usb.parse_peer_track_id(track_id)
        row = _track_row(request, data_dir, lender_id, stable_id)
    duration = row.get("duration_s")
    # When this laptop first saw the lent row: the only date it honestly knows (now, when the
    # row was evicted after it was read: it is in hand, and it is re-read on the next load).
    row_file = cache.entry_dir(_track_root(data_dir, lender_id, stable_id), lender_id, stable_id) / "track.json"
    try:
        seen_at = row_file.stat().st_mtime
    except FileNotFoundError:
        seen_at = datetime.now(UTC).timestamp()
    first_seen = datetime.fromtimestamp(seen_at, tz=UTC).isoformat()
    response.headers["ETag"] = f'"{hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()}"'
    return TrackOut(
        stable_id=track_id,
        title=row.get("title"),
        artist=row.get("artist"),
        album=row.get("album"),
        duration_ms=None if duration is None else round(float(duration) * 1000),
        bpm=row.get("bpm"),
        key=row.get("key"),
        rating=row.get("rating"),
        file_path=None,
        created_at=first_seen,
        updated_at=first_seen,
        has_rb_mapping=False,
        lyrics_available=False,
        auto_cues_available=False,
        stems_available=False,
        artwork_available=False,
    )


def _owned_playable(owned: dict[str, list[str]], row: dict[str, Any]) -> track_locations.PickedAudio | None:
    """The borrower's own playable AUDIO copy of ``row`` (``resolve_playable_audio``'s pick),
    or None. An owned row whose file is not playable here (drive offline, cloud-only) or is
    not ``audio/*`` is not a copy, so the peer's is used."""
    for local_sid in (sid for value in _row_hashes(row) for sid in owned.get(peer_usb.normalize_hash(value), [])):
        try:
            picked = rb_vendor.resolve_playable_audio(local_sid)
        except HTTPException as exc:
            log.info(
                "virtual usb: own copy %s of a lent track is not playable here (%s); using the peer's",
                local_sid,
                exc.detail,
            )
            continue
        if not cache.served_media_type(picked.media_type).startswith("audio/"):
            log.info(
                "virtual usb: own copy %s of a lent track is %r, not audio; using the peer's",
                local_sid,
                picked.media_type,
            )
            continue
        return picked
    return None


def _dedup_response(request: Request, row: dict[str, Any]) -> FileResponse | None:
    """The borrower's own copy of the same file, or None (see ``_owned_playable``)."""
    picked = _owned_playable(_owned_hashes(request), row)
    if picked is not None:
        return FileResponse(
            picked.path,
            media_type=cache.served_media_type(picked.media_type),
            headers={
                "Cache-Control": "no-store",
                "X-Audio-Source": "library-dedup",
                "X-Audio-Kind": picked.kind,
                "X-Content-Type-Options": "nosniff",
            },
        )
    return None


def _ensure_audio(
    request: Request, data_dir: Path, lender_id: str, stable_id: str, row: dict[str, Any]
) -> cache.CachedAudio:
    def peer() -> tuple[str, dict[str, str]]:
        base, headers = _verified_peer(request, lender_id)
        return f"{base}/api/v1/b2b/usb/export/tracks/{stable_id}/audio", headers

    booth_entry = booth_transfer.booth_entry(data_dir, lender_id, stable_id)
    if booth_entry is not None:
        # The booth transfer owns this track's bytes (parallel, verified, paced): a deck or
        # agent asking early never starts a second, single-stream download beside it.
        received = cache.cached_audio(booth_entry)
        if received is not None and received.verified:
            return received
        raise PeerUsbError(
            "VUSB_DOWNLOAD_IN_PROGRESS",
            f"{stable_id} is still being received by the booth transfer (GET /api/v1/b2b/booth/transfer)",
        )
    try:
        return cache.ensure_audio(
            _root(data_dir),
            lender_id,
            stable_id,
            peer=peer,
            hashes=_row_hashes(row),
            size_bytes=row.get("size_bytes"),
        )
    except PeerUsbError as exc:
        if exc.code in _STALE_ROW_REFUSALS:
            # The lender's file no longer matches the row cached for it (retagged, replaced):
            # drop the row so the next attempt reads the live export, not the stale one forever.
            (cache.entry_dir(_root(data_dir), lender_id, stable_id) / "track.json").unlink(missing_ok=True)
        raise


#: Download refusals that mean the cached track row is stale, not that the lender is hostile.
_STALE_ROW_REFUSALS = frozenset({"VUSB_HASH_MISMATCH", "VUSB_FILE_TOO_LARGE"})


# Separate GET and HEAD operations, each with its own operation id (one api_route with
# both methods emits a duplicate operationId, which breaks the generated api-types.ts).
@router.get(
    "/tracks/{track_id}/audio",
    response_class=FileResponse,
    operation_id="get_api_vusb_audio_api_v1_b2b_usb_tracks__track_id__audio_get",
)
@router.head(
    "/tracks/{track_id}/audio",
    response_class=FileResponse,
    operation_id="head_api_vusb_audio_api_v1_b2b_usb_tracks__track_id__audio_head",
)
def api_vusb_audio(track_id: str, request: Request, data_dir: Path = Depends(get_library_data_dir)) -> FileResponse:  # noqa: B008
    """The borrowed file: the borrower's own copy when the hashes match (no transfer),
    else the cache, filled from the lender on first use (resumable, verified)."""
    _refuse_when_off(request)
    with _typed():
        lender_id, stable_id = peer_usb.parse_peer_track_id(track_id)
        row = _track_row(request, data_dir, lender_id, stable_id)
        own = _dedup_response(request, row)
        if own is not None:
            return own
        entry = cache.entry_dir(_track_root(data_dir, lender_id, stable_id), lender_id, stable_id)
        if request.method == "HEAD":
            # A probe never starts a transfer; it says whether a load would be instant.
            audio = cache.lease(entry)
            if audio is None:
                raise PeerUsbError(
                    "VUSB_NOT_CACHED", "not cached yet: a GET (deck load or fetch) copies it from the peer"
                )
        else:
            audio = _leased_audio(request, data_dir, lender_id, stable_id, row)
    try:
        cache.mark_served(audio)
        return _LeasedFileResponse(
            audio.path,
            release=lambda: cache.release(entry),
            media_type=audio.media_type,
            headers={
                "Cache-Control": "no-store",
                "X-Audio-Source": "peer-usb-cache",
                "X-Audio-Kind": "local",
                "X-Content-Type-Options": "nosniff",
                "X-Peer-Verified": "1" if audio.verified else "0",
            },
        )
    except BaseException:
        cache.release(entry)
        raise


def _leased_audio(
    request: Request, data_dir: Path, lender_id: str, stable_id: str, row: dict[str, Any]
) -> cache.CachedAudio:
    """The cached audio, downloaded when absent, under a lease for the response serving it.
    An entry evicted between the download and the lease is fetched once more."""
    entry = cache.entry_dir(_track_root(data_dir, lender_id, stable_id), lender_id, stable_id)
    for _attempt in range(2):
        _ensure_audio(request, data_dir, lender_id, stable_id, row)
        audio = cache.lease(entry)
        if audio is not None:
            return audio
    raise PeerUsbError(
        "VUSB_CACHE_FULL", f"{stable_id} was evicted twice before it could be served: the cache is too full to hold it"
    )


def _anlz(
    request: Request, data_dir: Path, lender_id: str, stable_id: str, points: int, track_id: str
) -> dict[str, Any]:
    root = _track_root(data_dir, lender_id, stable_id)
    path = cache.entry_dir(root, lender_id, stable_id) / f"anlz-{points}.json"
    payload = cache.read_json(path) if points in CACHED_ANLZ_POINTS else None
    if payload is None:
        endpoint = _verified_peer(request, lender_id)
        payload = _peer_json(
            request, f"/api/v1/b2b/usb/export/tracks/{stable_id}/anlz?points={points}", ANLZ_TIMEOUT_S, endpoint
        )
        payload["stable_id"] = track_id
        payload["peer_lender_id"] = lender_id
        if points in CACHED_ANLZ_POINTS:
            cache.write_json_capped(root, path, payload)
    return payload


@router.get("/tracks/{track_id}/anlz")
def api_vusb_anlz(
    track_id: str,
    request: Request,
    points: int = Query(
        runtime_policy.ANLZ_POINTS_DEFAULT, ge=runtime_policy.ANLZ_POINTS_MIN, le=runtime_policy.ANLZ_POINTS_MAX
    ),
    data_dir: Path = Depends(get_library_data_dir),  # noqa: B008
) -> Response:
    """The lender's own analysis (grid, cues, phrases, waveform), cached per ``points``."""
    _refuse_when_off(request)
    with _typed():
        lender_id, stable_id = peer_usb.parse_peer_track_id(track_id)
        payload = _anlz(request, data_dir, lender_id, stable_id, points, track_id)
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    return Response(
        content=body,
        media_type="application/json",
        headers={
            "Cache-Control": "private, no-cache",
            "ETag": f'"{hashlib.sha256(body.encode()).hexdigest()}"',
        },
    )


@router.get("/tracks/{track_id}/hot-cues", response_model=list[HotCueSlotOut])
def api_vusb_hot_cues(
    track_id: str, request: Request, data_dir: Path = Depends(get_library_data_dir)
) -> list[HotCueSlotOut]:  # noqa: B008
    """Eight read-only slots from the lender's cues; edits stay in the deck's session."""
    _refuse_when_off(request)
    with _typed():
        lender_id, stable_id = peer_usb.parse_peer_track_id(track_id)
        payload = _anlz(request, data_dir, lender_id, stable_id, runtime_policy.ANLZ_POINTS_MIN, track_id)
        # The library's own /anlz omits ``cues`` for a track with no cue source (a local,
        # non-rekordbox track): absent is "no cues". Present, it must be a list of objects.
        cues = payload.get("cues", [])
        if not isinstance(cues, list) or not all(isinstance(cue, dict) for cue in cues):
            raise PeerUsbError(
                "VUSB_EXPORT_MALFORMED", f"the lender's analysis for {stable_id} has cues of the wrong shape"
            )
    return _hot_cue_slots(track_id, cues)


@router.get("/tracks/{track_id}/artwork")
def api_vusb_artwork(track_id: str, request: Request) -> Response:
    _refuse_when_off(request)
    with _typed():
        peer_usb.parse_peer_track_id(track_id)
        raise PeerUsbError("VUSB_NO_ARTWORK", "artwork is not lent in virtual USB v0")


@router.post("/tracks/{track_id}/fetch")
def api_vusb_fetch(track_id: str, request: Request, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    """Pre-cache a borrowed track (row, audio, the default anlz and the variant hot cues
    read) without a deck, so it loads with its cues after the peer is gone."""
    _refuse_when_off(request)
    with _typed():
        lender_id, stable_id = peer_usb.parse_peer_track_id(track_id)
        row = _track_row(request, data_dir, lender_id, stable_id)
        for points in sorted({runtime_policy.ANLZ_POINTS_DEFAULT, runtime_policy.ANLZ_POINTS_MIN}):
            _anlz(request, data_dir, lender_id, stable_id, points, track_id)
        if _dedup_response(request, row) is not None:
            return {"track_id": track_id, "source": "library-dedup", "bytes": 0, "verified": True}
        audio = _ensure_audio(request, data_dir, lender_id, stable_id, row)
    return {"track_id": track_id, "source": "peer-usb-cache", "bytes": audio.size, "verified": audio.verified}


@router.get("/cache")
def api_vusb_cache(request: Request, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    _refuse_when_off(request)
    return cache.status(_root(data_dir))


@router.delete("/cache")
def api_vusb_cache_clear(request: Request, data_dir: Path = Depends(get_library_data_dir)) -> dict[str, Any]:  # noqa: B008
    _refuse_when_off(request)
    with _typed():
        cleared = cache.clear(_root(data_dir))
    return {"cleared_entries": cleared, **cache.status(_root(data_dir))}
