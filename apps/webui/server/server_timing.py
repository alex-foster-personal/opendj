"""``Server-Timing: app;dur=<ms>`` on every HTTP response: the engine's own service time (PERF-DIAG).

A deck load fires several requests at one engine at once, so a client-side duration mixes queueing
with service and ``scripts/perf/amdahl_report.py`` withholds its ceiling (private-path-redacted Q45,
option a). This pure-ASGI layer reports the server side on its own: wall time from receiving the
request to sending the response start, in the W3C Server-Timing grammar
(https://www.w3.org/TR/server-timing/), readable from ``PerformanceResourceTiming.serverTiming``
and ``Response.headers``.

It wraps ``send`` only, so a streamed body (deck audio) is never buffered: the header goes out with
``http.response.start``, which makes its duration the time to first byte.

The same duration is recorded once per request as ``http.server.request`` in the OBS-12
aggregator (:func:`apps.webui.server.routes.telemetry_metrics.record_http_request`), tagged by
route template and status class so the series stay bounded. A request that raises before any
response start is recorded as a 5xx and the exception still propagates.
"""

from __future__ import annotations

import time

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .routes.telemetry_metrics import UNMATCHED_ROUTE, record_http_request

HEADER = "Server-Timing"
METRIC = "app"


def server_timing_value(duration_ms: float) -> str:
    """One W3C ``server-timing-metric``: ``app;dur=<ms>`` with one decimal."""
    return f"{METRIC};dur={duration_ms:.1f}"


class ServerTimingMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        response: dict[str, float | int] = {}

        async def send_with_timing(message: Message) -> None:
            if message["type"] == "http.response.start":
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                response.update(status=message["status"], elapsed_ms=elapsed_ms)
                MutableHeaders(scope=message).append(HEADER, server_timing_value(elapsed_ms))
            await send(message)

        try:
            await self.app(scope, receive, send_with_timing)
        finally:
            route_template = getattr(scope.get("route"), "path", None) or UNMATCHED_ROUTE
            record_http_request(
                scope["method"],
                route_template,
                int(response.get("status", 500)),
                float(response.get("elapsed_ms", (time.perf_counter() - started) * 1000.0)),
            )
