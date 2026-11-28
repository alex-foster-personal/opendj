"""Real-socket tests for the agentbox HTTP-to-HTTPS redirector."""

from __future__ import annotations

import http.client
from threading import Thread

import pytest

from apps.agentbox.http_redirect import (
    build_server,
    redirect_location,
    validate_target_origin,
)

TARGET = "https://agentbox.example-tailnet.ts.net"


def test_target_origin_is_fixed_https_only() -> None:
    assert validate_target_origin(f"{TARGET}/") == TARGET
    for invalid in (
        "http://agentbox.example-tailnet.ts.net",
        "https://agentbox.example-tailnet.ts.net:8443",
        "https://user@agentbox.example-tailnet.ts.net",
        "https://agentbox.example-tailnet.ts.net/path",
    ):
        with pytest.raises(ValueError):
            validate_target_origin(invalid)


def test_redirect_location_preserves_path_and_ignores_request_host() -> None:
    assert redirect_location(TARGET, "/performance?deck=2") == (f"{TARGET}/performance?deck=2")


def test_real_loopback_server_redirects_short_host_to_secure_fqdn() -> None:
    server = build_server(host="127.0.0.1", port=0, target_origin=TARGET)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = int(server.server_address[1])
        for request_host in (
            "agentbox",
            "agentbox.example-tailnet.ts.net",
            "attacker.example",
        ):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            connection.request(
                "GET",
                "/performance?deck=2",
                headers={"Host": request_host},
            )
            response = connection.getresponse()
            assert response.status == 307
            assert response.getheader("Location") == (f"{TARGET}/performance?deck=2")
            assert response.getheader("Cache-Control") == "no-store"
            response.read()
            connection.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
