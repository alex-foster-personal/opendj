"""Read-only library structure summaries from own-fast sidecars (issue #15209)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status

from apps.analysis_structure.contract import MAX_STABLE_ID_LENGTH, validate_stable_id
from apps.analysis_structure.http import build_service
from apps.webui.server.deps import get_library_data_dir
from apps.webui.server.structure_summary import LibraryStructureOut, summarize_structure

router = APIRouter(prefix="/library", tags=["library"])
MOUNT_UNDER_API_PREFIX = True

MAX_IDS = 200
MAX_RAW_IDS_LENGTH = MAX_IDS * MAX_STABLE_ID_LENGTH + (MAX_IDS - 1)


def _requested_ids(raw_ids: str) -> list[str]:
    """Validate the bounded comma-separated id list before any cache read."""
    tokens = raw_ids.split(",")
    if len(tokens) > MAX_IDS:
        raise ValueError(f"ids accepts at most {MAX_IDS} tokens")
    requested: list[str] = []
    for raw_token in tokens:
        token = raw_token.strip()
        if not token:
            continue
        validate_stable_id(token)
        if token not in requested:
            requested.append(token)
    if not requested:
        raise ValueError("ids must contain at least one stable id")
    return requested


@router.get("/structure", response_model=LibraryStructureOut, operation_id="get_library_structure")
def get_library_structure(
    ids: str = Query(..., min_length=1, max_length=MAX_RAW_IDS_LENGTH),
    data_dir: Path = Depends(get_library_data_dir),  # noqa: B008  # FastAPI DI
) -> LibraryStructureOut:
    """Return cache-only own-fast sections for up to 200 requested tracks.

    This issue #15209 mini-PRD endpoint reports zero-based measured bars from
    the selected library's sidecars. A missing, failed, old or unusable sidecar
    is ``null`` for that id. It never analyzes, writes, quarantines, or claims
    that the sidecar still matches current audio.
    """
    try:
        requested = _requested_ids(ids)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    service = build_service()
    structures = {}
    for stable_id in requested:
        cached = service.read_cached_own_fast(stable_id, data_dir)
        structures[stable_id] = None if cached is None else summarize_structure(cached)
    return LibraryStructureOut(structures=structures)


__all__ = ["MAX_IDS", "MAX_RAW_IDS_LENGTH", "MOUNT_UNDER_API_PREFIX", "get_library_structure", "router"]
