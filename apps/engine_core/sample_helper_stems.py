"""Engine adapter for sample-helper's existing ``stems.separate`` job."""

from __future__ import annotations

from fastapi import HTTPException, Request

from apps.engine_core.jobs.api import STEMS_JOB_ACTIVE, JobIn, enqueue_job
from apps.engine_core.jobs.runner import known_kinds
from apps.stems import job as stems_job
from apps.stems.errors import StemEnqueueUnavailable


def enqueue_sample_helper_stems(request: Request, stable_id: str) -> str:
    """Enqueue one stable id through the canonical jobs API.

    A duplicate active row is a successful adoption: the jobs API already
    returns the covering row in its structured 409, so the sample helper never
    creates a second separator for another requested part.
    """
    missing_facilities = [
        name for name in ("engine_cfg", "jobs_store", "jobs_runner") if getattr(request.app.state, name, None) is None
    ]
    if missing_facilities:
        raise StemEnqueueUnavailable("engine stem separation is unavailable: missing " + ", ".join(missing_facilities))
    if stems_job.JOB_KIND not in known_kinds():
        raise StemEnqueueUnavailable("stems.separate is not registered on this engine")
    try:
        job = enqueue_job(
            request,
            JobIn(kind=stems_job.JOB_KIND, payload={"stable_ids": [stable_id]}),
        )
    except HTTPException as exc:
        detail = exc.detail
        if (
            exc.status_code == 409
            and isinstance(detail, dict)
            and detail.get("code") == STEMS_JOB_ACTIVE
            and isinstance(detail.get("job"), dict)
            and isinstance(detail["job"].get("id"), str)
        ):
            return detail["job"]["id"]
        if exc.status_code in {400, 503}:
            message = detail.get("message") if isinstance(detail, dict) else str(detail)
            raise StemEnqueueUnavailable(str(message)) from exc
        raise
    job_id = job.get("id") if isinstance(job, dict) else None
    if not isinstance(job_id, str) or not job_id:
        raise StemEnqueueUnavailable("stems.separate returned no job id")
    return job_id


__all__ = ["enqueue_sample_helper_stems"]
