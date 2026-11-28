"""Global host allowlist and mutating-origin guard for the authless daemon.

Closes DNS-rebinding and cross-site simple-POST writes while preserving agent
and CLI parity: requests without an ``Origin`` header keep working.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import Scope

from apps.shared.allowed_hosts import ALLOWED_HOSTS_ENV, parse_allowed_hosts
from apps.shared.app_version import APP_VERSION
from apps.shared.sync_bind_guard import is_loopback_host
from apps.shared.telemetry.scrub import scrub_string
from apps.webui.port_config import _read_dotenv, _resolved_raw_value, default_dotenv_path
from apps.webui.server.ui_url import NAMED_LOCAL_HOST, named_origin

SHARE_ORIGIN_ENV = "MUSIC_DJ_SHARE_ORIGIN"
_LOOPBACK_HOSTNAMES: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
# UIURL-01: the one name admitted by default beside loopback. Exactly one name,
# never a `*.localhost` wildcard: DNS-rebinding protection rests on every
# admitted Host being one an attacker page cannot be served from.
_DEFAULT_ALLOWED_HOSTNAMES: frozenset[str] = _LOOPBACK_HOSTNAMES | {NAMED_LOCAL_HOST}
_MUTATING_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_BENCH_ORIGIN_REGEX = r"^http://(localhost|127\.0\.0\.1):87\d\d$"
# Fixed vite dev-server ports that a Playwright e2e suite serves the SPA
# from. The daemon derives its own trusted frontend origin from
# port_config (the .env pair), which those suites bypass by binding a
# compile-time port, so each one must be named here or every browser POST
# it makes is refused ORIGIN_NOT_ALLOWED. Provenance, one per entry:
#   5273  tests/e2e/vite.performance.config.ts
#   5275  tests/e2e/playwright.webkit-deckload.config.ts
#   5277  tests/e2e/vite.library-jobs.config.ts
#           (LIBRARY_JOBS_E2E_FRONTEND_PORT)
#   5332  tests/e2e/vite.pairing-arrow.config.ts (PAIRING_ARROW_FRONTEND_PORT)
_E2E_FRONTEND_PORTS: tuple[int, ...] = (5273, 5275, 5277, 5332)
_REQUEST_COMPLETION_LOG = logging.getLogger("uvicorn.error.request_completion")
_REQUEST_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"})
REQUEST_COMPLETION_EVENT = "http_request_completed"


class RequestGuardBindRefused(RuntimeError):
    """Refused to bind on a non-loopback address without an explicit host allowlist."""


@dataclass(frozen=True)
class TrustedOrigins:
    origins: tuple[str, ...]
    origin_regex: str | None


def request_route_label(scope: Scope) -> str:
    """Return only a registered route template, or a fixed unmatched label."""
    route = scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) and path.startswith("/") else "unmatched"


def _request_build_version(scope: Scope) -> str:
    app = scope.get("app")
    state = getattr(app, "state", None)
    version = getattr(state, "version", APP_VERSION)
    if not isinstance(version, str) or not version:
        version = APP_VERSION
    return scrub_string(version)


def log_request_completion(
    scope: Scope,
    *,
    request_id: str,
    status: int,
    duration_ms: float,
) -> None:
    """Emit the allowlisted, local completion record for one API response."""
    duration = duration_ms if math.isfinite(duration_ms) and duration_ms >= 0 else 0.0
    method = scope.get("method")
    record = {
        "event": REQUEST_COMPLETION_EVENT,
        "request_id": request_id,
        "method": method if isinstance(method, str) and method in _REQUEST_METHODS else "OTHER",
        "route": request_route_label(scope),
        "status": int(status),
        "duration_ms": duration,
        "build_version": _request_build_version(scope),
    }
    _REQUEST_COMPLETION_LOG.info(json.dumps(record, allow_nan=False, separators=(",", ":")))


def request_host(request: Request) -> str:
    """Bare hostname from Host / X-Forwarded-Host (first value, port stripped)."""
    forwarded = request.headers.get("x-forwarded-host", "")
    raw = forwarded.split(",", 1)[0] or request.headers.get("host") or ""
    host = raw.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        if end != -1:
            host = host[1:end]
        elif ":" in host:
            host = host[1:].rsplit(":", 1)[0]
    elif ":" in host:
        host = host.rsplit(":", 1)[0]
    return host


def resolve_allowed_hosts_from_environ(
    environ: Mapping[str, str] | None = None,
    *,
    dotenv_path: Path | None = None,
) -> list[str]:
    effective = os.environ if environ is None else environ
    raw = _resolved_raw_value(ALLOWED_HOSTS_ENV, effective, _read_dotenv(default_dotenv_path(dotenv_path)))
    return parse_allowed_hosts(raw)


def build_allowed_hostnames(
    share_config,
    *,
    environ: Mapping[str, str] | None = None,
    daemon_hostname: str | None = None,
) -> frozenset[str]:
    """Loopback + opendj.localhost + share-tunnel host + operator allowlist +
    this daemon's own configured hostname.

    ``daemon_hostname`` is ``app.state.hostname`` -- the same value the real
    entry point sets from ``MUSIC_DJ_HOSTNAME`` (``app_boot._build_default_app``) and
    every test fixture sets via ``create_app(hostname=...)``. Omitting it
    left a client that addresses this daemon by its own advertised LAN
    hostname (rather than a loopback IP) 403ing on every request.
    """
    hostnames = set(_DEFAULT_ALLOWED_HOSTNAMES)
    if share_config.host:
        hostnames.add(share_config.host)
    if daemon_hostname:
        hostnames.add(daemon_hostname.lower())
    for host in resolve_allowed_hosts_from_environ(environ):
        hostnames.add(host.lower())
    return frozenset(hostnames)


def build_trusted_origins(
    *,
    frontend_port: int | None,
    backend_port: int | None,
    share_config,
    environ: Mapping[str, str] | None = None,
) -> TrustedOrigins:
    effective = os.environ if environ is None else environ
    origins: list[str] = []
    if frontend_port is not None:
        origins.extend(
            [
                f"http://localhost:{frontend_port}",
                f"http://127.0.0.1:{frontend_port}",
                named_origin(frontend_port),
            ]
        )
    if backend_port is not None:
        origins.extend(
            [
                f"http://localhost:{backend_port}",
                f"http://127.0.0.1:{backend_port}",
                f"http://[::1]:{backend_port}",
                named_origin(backend_port),
            ]
        )
    share_origin = effective.get(SHARE_ORIGIN_ENV, "").strip()
    if not share_origin and share_config.host:
        share_origin = f"https://{share_config.host}"
    if share_origin:
        origins.append(share_origin)
    for port in _E2E_FRONTEND_PORTS:
        origins.extend(
            [
                f"http://localhost:{port}",
                f"http://127.0.0.1:{port}",
            ]
        )
    return TrustedOrigins(tuple(dict.fromkeys(origins)), _BENCH_ORIGIN_REGEX)


def install_request_guard(
    app,
    *,
    frontend_port: int | None,
    backend_port: int | None,
    enable_cors: bool,
    environ: Mapping[str, str] | None = None,
) -> None:
    share_config = app.state.share_config
    app.state.allowed_hostnames = build_allowed_hostnames(
        share_config,
        environ=environ,
        daemon_hostname=getattr(app.state, "hostname", None),
    )
    trusted = build_trusted_origins(
        frontend_port=frontend_port,
        backend_port=backend_port,
        share_config=share_config,
        environ=environ,
    )
    app.state.trusted_origins = trusted.origins
    app.state.trusted_origin_regex = trusted.origin_regex
    app.state.origin_guard_enabled = enable_cors


def assert_request_guard_bind_allowed(
    bind_host: str,
    environ: Mapping[str, str] | None = None,
) -> None:
    if is_loopback_host(bind_host):
        return
    allowed = resolve_allowed_hosts_from_environ(environ)
    if allowed:
        return
    raise RequestGuardBindRefused(
        f"refusing to bind on non-loopback {bind_host!r} without "
        f"{ALLOWED_HOSTS_ENV}: list the public hostname(s) the reverse "
        "proxy will present in Host (comma-separated bare names)."
    )


def _allowed_hostnames(request: Request) -> frozenset[str]:
    hostnames = getattr(request.app.state, "allowed_hostnames", None)
    if isinstance(hostnames, frozenset):
        return hostnames
    from apps.webui.server.share_gate import ShareConfig

    return build_allowed_hostnames(
        ShareConfig.from_environ(),
        daemon_hostname=getattr(request.app.state, "hostname", None),
    )


def _origin_allowed(request: Request, origin: str) -> bool:
    trusted = getattr(request.app.state, "trusted_origins", ())
    regex = getattr(request.app.state, "trusted_origin_regex", None)
    if origin in trusted:
        return True
    return bool(regex and re.fullmatch(regex, origin))


def host_allowlist_rejection(request: Request) -> Response | None:
    """The 403 for a host outside the allowlist, or None to let it through."""
    hostname = request_host(request)
    if hostname not in _allowed_hostnames(request):
        return JSONResponse(
            {
                "code": "HOST_NOT_ALLOWED",
                "message": f"host {hostname!r} is not in the configured allowlist",
            },
            status_code=403,
        )
    return None


def origin_guard_rejection(request: Request) -> Response | None:
    """The 403 for a mutating request from an untrusted origin, or None."""
    if not getattr(request.app.state, "origin_guard_enabled", False):
        return None
    if request.method not in _MUTATING_METHODS:
        return None
    origin = request.headers.get("origin")
    if not origin:
        return None
    if _origin_allowed(request, origin.strip()):
        return None
    return JSONResponse(
        {
            "code": "ORIGIN_NOT_ALLOWED",
            "message": f"origin {origin!r} is not in the trusted browser allowlist",
        },
        status_code=403,
    )


__all__ = [
    "ALLOWED_HOSTS_ENV",
    "RequestGuardBindRefused",
    "TrustedOrigins",
    "assert_request_guard_bind_allowed",
    "build_allowed_hostnames",
    "build_trusted_origins",
    "host_allowlist_rejection",
    "install_request_guard",
    "log_request_completion",
    "origin_guard_rejection",
    "parse_allowed_hosts",
    "request_host",
    "request_route_label",
    "resolve_allowed_hosts_from_environ",
]
