"""Detect DJ-app libraries read-only, then import on explicit request.

    GET /api/v1/setup/detect/dj-apps    one row per app the importer reads
    POST /api/v1/setup/import/dj-app   enqueue an explicit library import

Each row says where the app keeps its library (``default_source``), whether
it is there (``present``), missing (``absent``) or there but unreadable by
this process (``denied``), and what a dry read of it found. Detection writes
nothing: the counts come from the same reader the import uses, so a card
can show what an import would bring in before the user asks for one.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

from apps.adapters.library_import import VENDORS, Vendor, default_source, read_vendor
from apps.engine_core.jobs.api import JobOut
from apps.engine_core.jobs.store import ACTIVE_STATUSES, JobStore
from apps.engine_core.setup.detect import CODE_IMPORT_ALREADY_RUNNING
from apps.engine_core.setup.dj_app_jobs import SETUP_DJ_IMPORT_KIND, build_dj_import_argv
from apps.engine_core.setup.jobs import SETUP_IMPORT_KIND, SetupPayloadError
from apps.open_dj import Playlist
from apps.shared.engine_app_state import jobs_store_from_engine_request

router = APIRouter(prefix="/setup", tags=["setup"])

DjAppStatus = Literal["present", "absent", "denied"]


class DjAppOut(BaseModel):
    vendor: Vendor
    #: The library file or folder, or the path this process was refused.
    path: str | None
    status: DjAppStatus
    tracks: int | None = None
    playlists: int | None = None
    #: The reader's message when a present library could not be read.
    error: str | None = None


class DjAppsDetectionOut(BaseModel):
    apps: list[DjAppOut]


class DjAppImportIn(BaseModel):
    vendor: Vendor
    source: str


def _playlist_count(playlists: Iterable[Playlist]) -> int:
    return sum(1 + _playlist_count(p.children) for p in playlists)


def _detect(vendor: Vendor) -> DjAppOut:
    try:
        source = default_source(vendor)
    except PermissionError as exc:
        # A folder we may not open is not an empty one: say so, with its path.
        return DjAppOut(vendor=vendor, path=exc.filename and str(exc.filename), status="denied")
    if source is None:
        return DjAppOut(vendor=vendor, path=None, status="absent")
    try:
        read = read_vendor(vendor, source)
    except Exception as exc:  # noqa: BLE001 - any reader failure is reported on its row, never raised.
        return DjAppOut(vendor=vendor, path=str(source), status="present", error=str(exc) or type(exc).__name__)
    return DjAppOut(
        vendor=vendor,
        path=str(source),
        status="present",
        tracks=len(read.library.tracks),
        playlists=_playlist_count(read.library.playlists),
    )


def detect_dj_apps() -> list[DjAppOut]:
    """One row per vendor in ``VENDORS``, under the current user's home."""
    return [_detect(vendor) for vendor in VENDORS]


@router.get("/detect/dj-apps", response_model=DjAppsDetectionOut)
def detect_dj_apps_endpoint() -> DjAppsDetectionOut:
    """Report each DJ app's library WITHOUT importing or writing anything."""
    return DjAppsDetectionOut(apps=detect_dj_apps())


def _live_import(store: JobStore) -> dict[str, Any] | None:
    # SQLite's unlimited form keeps older live imports visible beyond the UI's list window.
    return next(
        (
            job
            for job in store.list(limit=-1)
            if job["kind"] in {SETUP_IMPORT_KIND, SETUP_DJ_IMPORT_KIND} and job["status"] in ACTIVE_STATUSES
        ),
        None,
    )


@router.post("/import/dj-app", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def start_dj_app_import(request: Request, body: DjAppImportIn) -> dict[str, Any]:
    """Queue a validated DJ-app import; progress and cancellation use jobs APIs."""
    payload = body.model_dump()
    try:
        build_dj_import_argv(payload)
    except SetupPayloadError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "setup_payload_invalid", "message": str(exc)},
        ) from exc
    store = jobs_store_from_engine_request(request)
    running = _live_import(store)
    if running is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": CODE_IMPORT_ALREADY_RUNNING,
                "message": f"setup import {running['id']} is already {running['status']}; "
                "cancel it before starting another",
            },
        )
    return store.enqueue(SETUP_DJ_IMPORT_KIND, payload)
