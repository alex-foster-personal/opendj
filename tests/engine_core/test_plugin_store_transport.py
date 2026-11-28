"""PLUG-6522b / PLUG-6522k over the production transport: a real HTTPS server, the real client.

The other plugin suites also fetch through :func:`apps.plugins.catalog.http_fetch`
from a shared local HTTPS server (see ``tests/plugins/plugin_kit.py``). This
suite runs its own server so it can also serve a redirect and an endless body,
and so HTTP status, redirects, streaming and the size cap are exercised as shipped.

[if] the store is reached over real HTTPS [then] install and screenshots work and every transport failure is a named fault, [else stop].
"""

from __future__ import annotations

import gzip
import ssl
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.engine_core.plugins_api import StoreConfig, mount_plugins
from apps.plugins.catalog import CatalogFetchError, http_fetch
from tests.plugins.plugin_kit import (
    LocalStore,
    module_plugin,
    restore_apps_path,  # noqa: F401  (autouse fixture)
    self_signed,
)

pytestmark = [pytest.mark.requirement(r) for r in ("PLUG-6522b", "PLUG-6522k")]

#: Served past the cap so the client must stop reading partway.
ENDLESS_CHUNK = b"x" * 65536


def _handler(store: LocalStore) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:  # keep test output clean
            return

        def do_GET(self) -> None:
            if self.path == "/gzip-bomb":  # 4 MiB of zeros in a few KiB, sent compressed
                packed = gzip.compress(b"\0" * (4 << 20))
                self.send_response(200)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(packed)))
                self.end_headers()
                self.wfile.write(packed)
                return
            if self.path == "/accept-encoding":  # echoes what the client asked for
                asked = (self.headers.get("Accept-Encoding") or "").encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(asked)))
                self.end_headers()
                self.wfile.write(asked)
                return
            if self.path == "/moved":
                self.send_response(302)
                self.send_header("Location", "/index/stable.json")
                self.end_headers()
                return
            if self.path == "/endless":
                self.send_response(200)
                self.end_headers()
                try:
                    for _ in range(64):  # 4 MiB, well past the cap the test asks for
                        self.wfile.write(ENDLESS_CHUNK)
                except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
                    pass  # the client hung up at its cap, which is the point
                return
            body = store.blobs.get(f"{store.origin}{self.path}")
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


@pytest.fixture
def served(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[LocalStore]:
    """A LocalStore whose bytes are served over HTTPS on 127.0.0.1."""
    cert, key = self_signed(tmp_path)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    store = LocalStore()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(store))
    server.socket = context.wrap_socket(server.socket, server_side=True)
    store.origin = f"https://127.0.0.1:{server.server_address[1]}"
    # The client trusts this one certificate and talks to it directly, as
    # httpx does for any host when SSL_CERT_FILE and NO_PROXY say so.
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    for var in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(var, "127.0.0.1,localhost")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield store
    finally:
        server.shutdown()
        server.server_close()


def _boot(data: Path, store: LocalStore) -> TestClient:
    app = FastAPI()
    mount_plugins(app, data, config=StoreConfig(fetch=http_fetch, base_url=store.base, trusted=store.trusted))
    return TestClient(app)


def test_list_install_restart_and_screenshots_over_real_https(tmp_path: Path, served: LocalStore) -> None:
    served.publish("stable", [module_plugin()])
    client = _boot(tmp_path / "data", served)
    listing = client.get("/api/v1/plugins", params={"refresh": True}).json()
    stable = next(c for c in listing["channels"] if c["channel"] == "stable")
    assert stable["fault"] is None, stable
    row = listing["plugins"][0]
    shot = row["listing"]["screenshots"][0]
    image = client.get(shot["url"])
    assert image.status_code == 200 and image.content.startswith(b"\x89PNG")
    body = {"channel": "stable", "accept_permissions": ["net:lan"], "archive_sha256": row["available_sha256"]}
    assert client.post("/api/v1/plugins/opendj.test-mod/install", json=body).status_code == 200
    restarted = _boot(tmp_path / "data", served)
    assert restarted.get("/api/v1/plugtest/ping").json() == {"pong": "opendj.test-mod"}


def test_transport_failures_are_named(served: LocalStore) -> None:
    served.publish("stable", [module_plugin()])
    index = served.blobs[f"{served.base}/stable.json"]
    assert http_fetch(f"{served.base}/stable.json") == index  # control
    assert http_fetch(f"{served.origin}/moved") == index  # redirects are followed
    with pytest.raises(CatalogFetchError) as missing:
        http_fetch(f"{served.origin}/index/nothing.json")
    assert missing.value.code == "http-status"
    with pytest.raises(CatalogFetchError) as endless:
        http_fetch(f"{served.origin}/endless", max_bytes=256 * 1024)
    assert endless.value.code == "too-large"
    assert http_fetch(f"{served.origin}/accept-encoding") == b"identity"  # never asks for a compressed body
    with pytest.raises(CatalogFetchError) as bomb:  # a compressed body is never inflated
        http_fetch(f"{served.origin}/gzip-bomb", max_bytes=256 * 1024)
    assert bomb.value.code == "encoded-body"
    with pytest.raises(CatalogFetchError, match="refusing non-https"):
        http_fetch(served.origin.replace("https://", "http://") + "/index/stable.json")
