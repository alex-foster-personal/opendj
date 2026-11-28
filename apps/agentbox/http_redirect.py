"""Tailnet-only HTTP redirector for the agentbox short MagicDNS name.

Tailscale Serve can expose an HTTP listener, but it does not synthesize an
HTTP-to-HTTPS redirect.  This deliberately tiny loopback service supplies
that missing response.  The destination host comes from configuration, never
from the request Host header.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

LOOPBACK_BIND_HOSTS = frozenset({"127.0.0.1", "localhost"})
HOST_HEADER_LIMIT = 512
REQUEST_PATH_LIMIT = 2048
USER_AGENT_HEADER_LIMIT = 2048


def _utc_millis_z() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _bounded_header(headers: Mapping[str, str], name: str, *, limit: int, default: str = "") -> str:
    """Return a header value truncated to ``limit`` characters."""
    return headers.get(name, default)[:limit]


def validate_target_origin(value: str) -> str:
    """Return a canonical HTTPS origin or raise ``ValueError``."""
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ValueError("target origin must be a bare https://hostname origin")
    if parsed.port not in {None, 443}:
        raise ValueError("target origin must use the default HTTPS port")
    return f"https://{parsed.hostname}"


def _redirect_location(validated_origin: str, request_target: str) -> str:
    """Join a pre-validated origin with the request path/query."""
    if not request_target.startswith("/"):
        request_target = f"/{request_target}"
    if any(char in request_target for char in "\r\n"):
        raise ValueError("request target contains a control character")
    return f"{validated_origin}{request_target}"


def redirect_location(target_origin: str, request_target: str) -> str:
    """Build a fixed-host redirect while preserving the request path/query."""
    return _redirect_location(validate_target_origin(target_origin), request_target)


def handler_for(target_origin: str) -> type[BaseHTTPRequestHandler]:
    """Create the request handler after validating the fixed destination."""
    origin = validate_target_origin(target_origin)

    class RedirectHandler(BaseHTTPRequestHandler):
        def _redirect(self) -> None:
            location = _redirect_location(origin, self.path)
            request_path = urlsplit(self.path).path
            record = {
                "received_at": _utc_millis_z(),
                "kind": "http-redirect",
                "client_ip": self.client_address[0],
                "forwarded_for": self.headers.get("X-Forwarded-For"),
                "tailscale_user_login": self.headers.get("Tailscale-User-Login"),
                "tailscale_user_name": self.headers.get("Tailscale-User-Name"),
                "request_host": _bounded_header(self.headers, "Host", limit=HOST_HEADER_LIMIT),
                "path": request_path[:REQUEST_PATH_LIMIT],
                "user_agent": _bounded_header(self.headers, "User-Agent", limit=USER_AGENT_HEADER_LIMIT),
            }
            print(json.dumps(record, ensure_ascii=False, sort_keys=True), flush=True)
            self.send_response(307)
            self.send_header("Location", location)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            self._redirect()

        def do_HEAD(self) -> None:
            self._redirect()

        def log_message(self, format: str, *args: object) -> None:
            # _redirect emits one bounded JSON record without query strings.
            del format, args

    return RedirectHandler


def build_server(*, host: str, port: int, target_origin: str) -> ThreadingHTTPServer:
    """Build the real loopback HTTP server used in production and tests."""
    if host not in LOOPBACK_BIND_HOSTS:
        raise ValueError("redirector must bind to loopback")
    return ThreadingHTTPServer((host, port), handler_for(target_origin))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="apps.agentbox.http_redirect")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--target-origin", required=True)
    args = parser.parse_args(argv)
    server = build_server(
        host=args.host,
        port=args.port,
        target_origin=args.target_origin,
    )
    print(
        f"HTTP redirect listening on {args.host}:{args.port} -> {validate_target_origin(args.target_origin)}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
