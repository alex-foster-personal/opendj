"""``GET /tracks/{stable_id}/sources``: the Source column for one track (LIBUX-16794).

The agent twin of the library's Source cell. Listing rows carry the same
``sources`` list (``GET /tracks``, ``GET /tracks/index``, playlist detail);
this route answers for one track without paging a listing. Same read model:
stored ``track_sources`` rows first-found first, else the derived rekordbox or
folder source, else an empty list.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from apps.spotify.track_sources import sources_for_tracks

from ..models_track_source import TrackSourceOut
from ..rb_vendor_pkg.track_rows import bulk_rb_meta, row_sources

router = APIRouter(prefix="/tracks", tags=["tracks"])
MOUNT_UNDER_API_PREFIX = True


class TrackSourcesOut(BaseModel):
    stable_id: str
    sources: list[TrackSourceOut]


def _state_db_path(request: Request) -> Path:
    configured_path = getattr(request.app.state, "state_db_path", None)
    if configured_path is None:
        raise HTTPException(500, {"code": "STATE_DB_UNAVAILABLE", "message": "state database path is not configured"})
    return Path(configured_path)


@router.get("/{stable_id}/sources", response_model=TrackSourcesOut)
def get_track_sources(stable_id: str, request: Request) -> TrackSourcesOut:
    """Where one track was sourced from; 404 ``TRACK_NOT_FOUND`` for an unknown or deleted id."""
    state_db = _state_db_path(request)
    conn = sqlite3.connect(f"file:{state_db}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "SELECT file_path FROM tracks WHERE stable_id = ? AND deleted_at IS NULL", (stable_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(404, {"code": "TRACK_NOT_FOUND", "message": f"no live track {stable_id}"})
        stored = sources_for_tracks(conn, [stable_id]).get(stable_id)
    finally:
        conn.close()
    has_rb_mapping = stable_id in bulk_rb_meta([stable_id], state_db_path=state_db)
    sources = row_sources(stored, has_rb_mapping=has_rb_mapping, file_path=row[0])
    return TrackSourcesOut(stable_id=stable_id, sources=[TrackSourceOut(**s) for s in sources])
