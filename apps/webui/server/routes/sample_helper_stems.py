"""Stem selection for a materialized sample-helper download.

The client materializes the staged batch first, then sends the returned
``stable_id`` here.  A validated existing bundle is immediately playable;
otherwise the engine callback queues the existing ``stems.separate`` job and
the client observes that job before asking for the bundle again.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal, NoReturn

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from apps.stems.artifacts import (
    ROFORMER_PARTS,
    STEM_PARTS,
    StemArtifactError,
    StemBundleNotFoundError,
    load_stem_bundle,
    stem_label_clip_api_path,
    stem_roots,
    validate_stable_id,
)
from apps.stems.errors import StemEnqueueUnavailable
from apps.stems.selection import has_bundle
from apps.webui.server.routes.stems_bundle import _read_barrier, _stem_roots, _stems_dir

router = APIRouter(prefix="/sample-helper", tags=["sample-helper"])
MOUNT_UNDER_API_PREFIX = True

SampleStemPart = Literal["vocals", "drums", "bass", "other", "instrumental"]
_KNOWN_PARTS = frozenset((*STEM_PARTS, *ROFORMER_PARTS))


class SampleStemIn(BaseModel):
    """A part request for a materialized staged sample."""

    stable_id: str = Field(min_length=1, max_length=128)
    part: SampleStemPart
    enqueue_if_missing: bool = True


class SampleStemReadyOut(BaseModel):
    status: Literal["ready"] = "ready"
    stable_id: str
    part: SampleStemPart
    preview_url: str


class SampleStemQueuedOut(BaseModel):
    status: Literal["queued"] = "queued"
    stable_id: str
    part: SampleStemPart
    job_id: str


class SampleStemUnavailableDetail(BaseModel):
    code: Literal["STEMS_UNAVAILABLE"]
    message: str


class SampleStemErrorDetail(BaseModel):
    code: str
    message: str


class SampleStemErrorOut(BaseModel):
    """The structured ``detail`` wrapper used by route-level refusals."""

    detail: SampleStemErrorDetail


class SampleStemValidationErrorOut(BaseModel):
    """FastAPI's body-validation shape for malformed stem requests."""

    detail: list[dict[str, Any]]


SampleStemOut = Annotated[
    SampleStemReadyOut | SampleStemQueuedOut,
    Field(discriminator="status"),
]


def _unavailable(message: str) -> NoReturn:
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={"code": "STEMS_UNAVAILABLE", "message": message},
    )


def _roots(request: Request) -> tuple[Path, ...]:
    configured = _stem_roots(request)
    return configured if configured is not None else stem_roots(_stems_dir(request))


def _state_db_path(request: Request) -> Path | None:
    configured = getattr(request.app.state, "state_db_path", None)
    if configured is not None:
        return configured
    engine_cfg = getattr(request.app.state, "engine_cfg", None)
    if engine_cfg is not None:
        return engine_cfg.state_db
    return None


def _audio_path(request: Request, stable_id: str) -> Path:
    db_path = _state_db_path(request)
    if db_path is None:
        _unavailable("the engine state database is not mounted")
    try:
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            row = connection.execute(
                "SELECT file_path FROM tracks WHERE stable_id = ? AND deleted_at IS NULL",
                (stable_id,),
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        _unavailable(f"the engine state database could not be read: {exc}")
    if row is None or not row[0]:
        _unavailable(f"no materialized audio exists for stable_id {stable_id!r}")
    audio_path = Path(row[0])
    if not audio_path.is_file():
        _unavailable(f"materialized audio is not on disk for stable_id {stable_id!r}")
    return audio_path


def _ready_bundle(request: Request, stable_id: str, part: SampleStemPart):
    roots = _roots(request)
    if not any(has_bundle(stable_id, root) for root in roots):
        return None
    try:
        with _read_barrier(stable_id, request):
            bundle = load_stem_bundle(
                stable_id,
                stems_dir=_stems_dir(request),
                roots=roots,
            )
    except StemBundleNotFoundError:
        return None
    except StemArtifactError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "STEM_ARTIFACT_INVALID", "message": str(exc)},
        ) from exc
    if part not in bundle.parts:
        _unavailable(f"the {bundle.layout} bundle for {stable_id!r} has no {part} part")
    return bundle


@router.post(
    "/stems",
    response_model=SampleStemOut,
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_202_ACCEPTED: {
            "model": SampleStemQueuedOut,
            "description": "stems.separate was queued or an active job was adopted",
        },
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": SampleStemErrorOut | SampleStemValidationErrorOut,
            "description": "the stable id or existing bundle is invalid",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": SampleStemErrorOut,
            "description": "no audio, worker, capability, or usable bundle is available",
        },
    },
)
def select_sample_stem(
    body: SampleStemIn,
    request: Request,
    response: Response,
) -> SampleStemReadyOut | SampleStemQueuedOut:
    """Return a real bundle part, or enqueue separation once for this sample.

    ``enqueue_if_missing=False`` is a resolution-only check used after a job
    ends; it never creates another job.  The engine callback is absent on a
    legacy boot, so that boot can still play an existing bundle but refuses a
    new separation explicitly.
    """
    try:
        validate_stable_id(body.stable_id)
    except StemArtifactError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "INVALID_STABLE_ID", "message": str(exc)},
        ) from exc
    if body.part not in _KNOWN_PARTS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "INVALID_STEM_PART", "message": f"unsupported stem part {body.part!r}"},
        )

    bundle = _ready_bundle(request, body.stable_id, body.part)
    if bundle is not None:
        return SampleStemReadyOut(
            stable_id=body.stable_id,
            part=body.part,
            preview_url=stem_label_clip_api_path(body.stable_id, body.part),
        )
    if not body.enqueue_if_missing:
        _unavailable(
            f"no validated {body.part} bundle exists for {body.stable_id!r}; separation did not produce a playable part"
        )

    _audio_path(request, body.stable_id)
    enqueue: Callable[[Request, str], str] | None = getattr(request.app.state, "sample_helper_stems_enqueue", None)
    if enqueue is None:
        _unavailable("stems.separate is not available on this engine boot")
    try:
        job_id = enqueue(request, body.stable_id)
    except StemEnqueueUnavailable as exc:
        _unavailable(str(exc))
    response.status_code = status.HTTP_202_ACCEPTED
    return SampleStemQueuedOut(
        stable_id=body.stable_id,
        part=body.part,
        job_id=job_id,
    )


__all__ = [
    "MOUNT_UNDER_API_PREFIX",
    "SampleStemIn",
    "SampleStemOut",
    "SampleStemErrorOut",
    "SampleStemErrorDetail",
    "SampleStemQueuedOut",
    "SampleStemReadyOut",
    "SampleStemUnavailableDetail",
    "SampleStemValidationErrorOut",
    "router",
    "select_sample_stem",
]
