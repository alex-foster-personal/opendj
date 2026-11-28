"""``X-Request-Id`` on every HTTP response, logged with server errors (#15617).

A person who hits a failed call can quote the id, and a maintainer can find
that request in the log. A well-formed inbound ``X-Request-Id`` (8 to 64
letters, digits or hyphens) is kept, so a caller's own id carries through;
anything else gets a fresh ``uuid4().hex``.

Pure ASGI and ``send``-only, like ``server_timing``: a streamed body is never
buffered. An exception that escapes the app before the response starts would
otherwise reach Starlette's outer error layer, which answers 500 without this
header; here it is logged with the id, answered 500 with the header, and
re-raised so the error layer still logs the traceback.

While a request runs, ``current_request_id()`` answers its id, so the shared
error handlers can put the same id in the typed error body (#12940).
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from contextvars import ContextVar

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from apps.shared.telemetry.scrub import scrub_string

from .request_guard import log_request_completion, request_route_label

HEADER = "X-Request-Id"
_INBOUND = re.compile(r"[A-Za-z0-9-]{8,64}")

log = logging.getLogger(__name__)

_CURRENT: ContextVar[str | None] = ContextVar("request_id", default=None)


def current_request_id() -> str | None:
    """The id of the request being served, or None outside one."""
    return _CURRENT.get()


def request_id_for(inbound: str | None) -> str:
    """The inbound id when it is well formed, else a fresh 32-hex id."""
    if inbound is not None and _INBOUND.fullmatch(inbound) and scrub_string(inbound) == inbound:
        return inbound
    return uuid.uuid4().hex


class RequestIdMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_api_request = scope.get("path") == "/api" or str(scope.get("path", "")).startswith("/api/")
        started_at = time.perf_counter()
        request_id = request_id_for(Headers(scope=scope).get(HEADER))
        response_started = False
        response_status: int | None = None
        completion_logged = False

        async def send_with_id(message: Message) -> None:
            nonlocal completion_logged, response_started, response_status
            if message["type"] == "http.response.start":
                response_started = True
                response_status = message["status"]
                MutableHeaders(scope=message)[HEADER] = request_id
                if message["status"] >= 500:
                    _log_failure(scope, message["status"], request_id)
            await send(message)
            if (
                is_api_request
                and message["type"] == "http.response.body"
                and not message.get("more_body", False)
                and response_status is not None
                and not completion_logged
            ):
                completion_logged = True
                log_request_completion(
                    scope,
                    request_id=request_id,
                    status=response_status,
                    duration_ms=(time.perf_counter() - started_at) * 1000.0,
                )

        token = _CURRENT.set(request_id)
        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            if not response_started:
                response = PlainTextResponse("Internal Server Error", status_code=500)
                await response(scope, receive, send_with_id)
            raise
        finally:
            _CURRENT.reset(token)


def _log_failure(scope: Scope, status: int, request_id: str) -> None:
    log.warning(
        "HTTP %s %s answered %s request_id=%s",
        scope.get("method"),
        request_route_label(scope),
        status,
        request_id,
    )
