"""CRASH-16130: the local crash list for agents and the next-launch notice.

GET  /api/v1/crashes?unseen=true&limit=50  - newest first, with build, mode and log tail
POST /api/v1/crashes/seen {"ids": [...]}   - mark crashes as offered

Written by the Electron shell and the engine (``apps.shared.crash_log``);
read here and by ``opendj crashes``. Nothing is uploaded.

-Claude
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from apps.shared.crash_log import CrashPaths, mark_seen, read_crashes
from apps.shared.paths import DATA_DIR

MOUNT_UNDER_API_PREFIX = True
router = APIRouter(prefix="/crashes", tags=["crashes"])

MAX_LIMIT = 500


class CrashListOut(BaseModel):
    path: str
    total: int
    unseen_count: int
    malformed_lines: int
    crashes: list[dict[str, Any]]


class CrashSeenIn(BaseModel):
    ids: list[str] = Field(min_length=1)


class CrashSeenOut(BaseModel):
    newly_seen: int


def _paths(request: Request) -> CrashPaths:
    configured = getattr(request.app.state, "data_dir", None)
    return CrashPaths(Path(configured) if configured is not None else DATA_DIR)


@router.get("", response_model=CrashListOut)
def list_crashes(
    request: Request,
    unseen: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=MAX_LIMIT),
) -> CrashListOut:
    try:
        return CrashListOut(**read_crashes(_paths(request), unseen_only=unseen, limit=limit))
    except ValueError as error:
        raise HTTPException(status_code=500, detail={"code": "CRASH_SEEN_CORRUPT", "message": str(error)}) from error


@router.post("/seen", response_model=CrashSeenOut)
def mark_crashes_seen(request: Request, body: CrashSeenIn) -> CrashSeenOut:
    return CrashSeenOut(newly_seen=mark_seen(_paths(request), body.ids))
