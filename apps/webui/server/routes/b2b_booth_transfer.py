"""B2BBOOTH-48: ``GET /api/v1/b2b/booth/transfer``, per-track transfer status (agent parity).

Answers the booth transfer's whole status: every track the booth loaded and how this laptop
resolved it (``local``, ``owned``, ``receiving NN%``, ``ready`` with the borrower id, ``failed``
with the reason), the deck resolutions, the booth cache's files and bytes, what this laptop
lends, the pacing state (rate, base and current door round trip, queueing delay) and the last
delete-after-the-set. CLI: ``opendj b2b_booth transfer``. Same refusals as every booth route
(403 while ``link.tempo_sync`` or ``b2b.shared_booth`` is off).

B2BBOOTH-103: ``GET /api/v1/b2b/booth/describe/{stable_id}``, the wire descriptor of one of THIS
laptop's tracks (``load.track`` in BOOTH-CONTRACT.md "Messages"): the page proposes a booth load
with it (``booth-wire.svelte.ts`` ``describeTrack``). ``sha256`` and ``bytes`` are of the file the
partner will fetch (the same ``resolve_playable_audio`` pick the virtual USB serves), hashed
through the booth's own hash cache, so they always verify. CLI: ``opendj b2b_booth describe <id>``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from apps.b2b_session import peer_usb
from apps.b2b_session.peer_usb import PeerUsbError
from apps.shared.hashing import HashCache

from .. import rb_vendor
from ..backend import StateBackend
from ..deps import get_library_data_dir, get_read_state
from . import b2b_booth, b2b_booth_transfer_hook

router = APIRouter(prefix="/b2b/booth", tags=["link"])
MOUNT_UNDER_API_PREFIX = True


@router.get("/transfer")
def api_booth_transfer(request: Request) -> dict[str, Any]:
    """Per-track transfer status and the hook's sync count (read only: the engine's commit watcher drives it)."""
    b2b_booth._refuse(request)
    return b2b_booth_transfer_hook.status(request.app)


@router.get("/describe/{stable_id}")
def api_booth_describe(
    request: Request,
    stable_id: str,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008
    data_dir: Path = Depends(get_library_data_dir),  # noqa: B008
) -> dict[str, Any]:
    """The booth ``load`` descriptor of this laptop's track ``stable_id``: 422 for an id that cannot
    travel, 404 for no such track, the playable-audio refusal when its file cannot be served."""
    b2b_booth._refuse(request)
    try:
        peer_usb.require_stable_id(stable_id)
    except PeerUsbError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)}) from exc
    track = backend.get_tracks_bulk([stable_id]).get(stable_id)
    if track is None:
        raise HTTPException(
            status_code=404, detail={"code": "track_not_found", "message": f"no track {stable_id} in this library"}
        )
    path = rb_vendor.resolve_playable_audio(stable_id).path
    with HashCache(data_dir / b2b_booth_transfer_hook.HASH_CACHE_RELPATH) as hashes:
        sha256 = peer_usb.normalize_hash(hashes.hash_with_cache(path))
    return {
        "sha256": sha256,
        "bytes": path.stat().st_size,
        "title": track.title or "",
        "artist": track.artist or "",
        "bpm": track.bpm,
        "key": track.key,
        "duration_s": (track.duration_ms or 0) / 1000.0,
        "owner_track_id": stable_id,
    }
