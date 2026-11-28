"""#15617: every HTTP response carries an X-Request-Id, logged with a server error.

[if] a response lacks X-Request-Id, two calls share one, a bad inbound id is kept, or a 500 log omits the id [then] fail, [else stop].
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend

pytestmark = pytest.mark.requirement("WEBUI-15964")

HEX32 = re.compile(r"[0-9a-f]{32}")


@pytest.fixture
def app() -> FastAPI:
    app = create_app(backend=InMemoryBackend(), bind_host="127.0.0.1", hostname="test-host", mount_frontend=False)

    def boom() -> None:
        raise RuntimeError("boom")

    app.add_api_route("/test-only/boom", boom)
    return app


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def test_ok_and_not_found_both_carry_a_fresh_32_hex_id(client: TestClient) -> None:
    ok = client.get("/api/v1/playlists")
    missing = client.get("/api/v1/no-such-route-15617")
    again = client.get("/api/v1/playlists")

    assert (ok.status_code, missing.status_code) == (200, 404)
    ids = [r.headers["X-Request-Id"] for r in (ok, missing, again)]
    assert all(HEX32.fullmatch(i) for i in ids), ids
    assert len(set(ids)) == 3


def test_a_well_formed_inbound_id_is_echoed(client: TestClient) -> None:
    r = client.get("/api/v1/playlists", headers={"X-Request-Id": "abcd-1234-efgh"})
    assert r.headers["X-Request-Id"] == "abcd-1234-efgh"


@pytest.mark.parametrize("inbound", ["has some spaces", "a" * 200])
def test_a_malformed_inbound_id_is_replaced(client: TestClient, inbound: str) -> None:
    r = client.get("/api/v1/playlists", headers={"X-Request-Id": inbound})
    assert HEX32.fullmatch(r.headers["X-Request-Id"])


def test_a_raising_route_answers_500_with_the_id_and_logs_it(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="apps.webui.server.request_id"):
        r = client.get("/test-only/boom")

    assert r.status_code == 500
    request_id = r.headers["X-Request-Id"]
    assert HEX32.fullmatch(request_id)
    logged = [rec.getMessage() for rec in caplog.records if rec.name == "apps.webui.server.request_id"]
    assert any(request_id in m and "/test-only/boom" in m and "500" in m for m in logged), logged
