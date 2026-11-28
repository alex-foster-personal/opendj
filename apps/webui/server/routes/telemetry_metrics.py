"""Metric samples from the browser, the Electron shell and the Rust engine (OBS-12).

Every process that is not this one reports latency and counts HERE, so one
aggregator, one scrubber and one consent gate govern every
metric the app could send. The browser ships no Sentry code (OBS-06), the
shell has none, and the Rust engine has no network path of its own; each
posts batches of samples and this route folds them into
:data:`apps.shared.telemetry.metrics.METRICS` with an ``origin`` tag.

``GET`` returns the current, unflushed window, which is how an agent or the
coverage report checks that a surface is actually emitting.

The engine's own HTTP traffic lands here too: ``ServerTimingMiddleware`` calls
:func:`record_http_request` once per request, giving request, error and
latency measures as ``http.server.request``. Its tags come from fixed sets
(method, route template, status class, outcome), so the series stay bounded.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from apps.shared.telemetry.metrics import METRICS, NAME_RE

router = APIRouter(prefix="/telemetry/metrics", tags=["telemetry-metrics"])
MOUNT_UNDER_API_PREFIX = True

MAX_SAMPLES_PER_BATCH = 500

HTTP_REQUEST_METRIC = "http.server.request"
UNMATCHED_ROUTE = "unmatched"
_KNOWN_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})


def record_http_request(method: str, route_template: str, status_code: int, duration_ms: float) -> None:
    """Record one served HTTP request as a bounded ``http.server.request`` sample.

    ``route_template`` is the matched route path (``/tracks/{stable_id}``), never the
    concrete path. Only a 5xx sets ``error``: server errors are the error rate, while a
    4xx is a client error, counted through ``status=4xx``.
    """
    upper = method.upper()
    tags = {
        "method": upper if upper in _KNOWN_METHODS else "OTHER",
        "route": route_template,
        "status": f"{status_code // 100}xx",
        "outcome": "error" if status_code >= 500 else "ok",
    }
    METRICS.record(HTTP_REQUEST_METRIC, duration_ms, tags=tags, error=status_code >= 500)


def http_request_totals(rows: list[dict[str, Any]]) -> dict[str, int]:
    """Sum the ``http.server.request`` rows into request, client-error and server-error totals."""
    http_rows = [row for row in rows if row["name"] == HTTP_REQUEST_METRIC]
    return {
        "count": sum(row["count"] for row in http_rows),
        "client_errors": sum(row["count"] for row in http_rows if row["tags"].get("status") == "4xx"),
        "server_errors": sum(row["count"] for row in http_rows if row["tags"].get("status") == "5xx"),
    }


class MetricSampleIn(BaseModel):
    """One sample: a metric name, an optional duration, label tags, an error flag."""

    name: str = Field(min_length=1, max_length=80)
    value_ms: float | None = Field(default=None, ge=0, le=86_400_000)
    tags: dict[str, str | int | float | bool] = Field(default_factory=dict, max_length=8)
    error: bool = False


class MetricBatchIn(BaseModel):
    """One posted batch from one origin, at most MAX_SAMPLES_PER_BATCH samples."""

    origin: Literal["browser", "shell", "rust-engine"]
    samples: list[MetricSampleIn] = Field(max_length=MAX_SAMPLES_PER_BATCH)


class MetricBatchOut(BaseModel):
    """How many samples of the batch were recorded and how many refused."""

    accepted: int
    rejected: int


@router.post("", response_model=MetricBatchOut, status_code=202)
def ingest_metric_samples(batch: MetricBatchIn) -> MetricBatchOut:
    """Fold one batch into the aggregator. Unknown tag keys are dropped there."""
    accepted = rejected = 0
    for sample in batch.samples:
        if not NAME_RE.match(sample.name):
            rejected += 1
            continue
        tags: dict[str, Any] = {**sample.tags, "origin": batch.origin}
        METRICS.record(sample.name, sample.value_ms, tags=tags, error=sample.error)
        accepted += 1
    return MetricBatchOut(accepted=accepted, rejected=rejected)


@router.get("")
def current_metric_window() -> dict[str, Any]:
    """The unflushed window plus where summaries go. Read-only, local only."""
    series = METRICS.snapshot()
    return {
        "series": series,
        "http_requests": http_request_totals(series),
        "local_log_dir": str(METRICS.log_dir) if METRICS.log_dir else None,
        "forwarding": METRICS.forwarder is not None,
        "rejected_names": METRICS.rejected_names,
        "dropped_pending": METRICS.dropped_pending,
    }
