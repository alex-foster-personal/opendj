"""Localhost relay to OpenRouter for the sandboxed montage engine (MONTAGE-TUE17).

The engine runs under sandbox-exec with network limited to localhost. OJ's model calls go to
MDT_OPENROUTER_BASE_URL; pointing that here lets OJ make real requests while the engine still
reaches nothing but localhost. This relay forwards to ONE host only (openrouter.ai), streams
the response back unchanged, and refuses every other path.

Usage: python3 oj_relay.py <port>
Requirements:
    [if] a request path does not start with /api/v1/ [then] 404 and nothing is forwarded, [else stop]
    [if] OpenRouter streams [then] the client receives each chunk as it arrives, [else stop]
"""

from __future__ import annotations

import http.client
import ssl
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM_HOST = "openrouter.ai"
HOP_HEADERS = {"host", "connection", "keep-alive", "transfer-encoding", "content-length", "accept-encoding"}


class Relay(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _forward(self) -> None:
        if not self.path.startswith("/api/v1/"):
            self.send_error(404, "relay forwards /api/v1/ to openrouter.ai only")
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_HEADERS}
        conn = http.client.HTTPSConnection(UPSTREAM_HOST, timeout=120, context=ssl.create_default_context())
        conn.request(self.command, self.path, body=body, headers=headers)
        resp = conn.getresponse()
        self.send_response(resp.status)
        for key, value in resp.getheaders():
            if key.lower() not in HOP_HEADERS:
                self.send_header(key, value)
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()
        while chunk := resp.read1(65536):
            self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")
        conn.close()

    do_GET = do_POST = _forward

    def log_message(self, fmt: str, *args: object) -> None:
        sys.stderr.write(f"[relay] {self.command} {self.path.split('?')[0]} {fmt % args}\n")


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Relay).serve_forever()
