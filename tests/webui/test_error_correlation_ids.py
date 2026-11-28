"""#12940: a shared API error carries its X-Request-Id in the typed error body too.

[if] an error body lacks the response's X-Request-Id, two failing calls share one, or a bad inbound id reaches the body [then] fail, [else stop].
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.app import create_app
from apps.webui.server.backend import ConflictError, InMemoryBackend, NotFoundError
from apps.webui.server.request_id import current_request_id

pytestmark = pytest.mark.requirement("PLATFORM-15975")

HEX32 = re.compile(r"[0-9a-f]{32}")


@pytest.fixture
def app() -> FastAPI:
    app = create_app(backend=InMemoryBackend(), bind_host="127.0.0.1", hostname="test-host", mount_frontend=False)

    def missing() -> None:
        raise NotFoundError("track gone-12940 not found")

    def stale() -> None:
        raise ConflictError(current={"id": "x"}, etag='"e1"')

    app.add_api_route("/test-only/missing-12940", missing)
    app.add_api_route("/test-only/stale-12940", stale)
    return app


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def test_an_error_body_carries_the_response_header_id(client: TestClient) -> None:
    for path, code in (("/test-only/missing-12940", 404), ("/test-only/stale-12940", 409)):
        r = client.get(path)
        assert r.status_code == code
        header = r.headers["X-Request-Id"]
        assert HEX32.fullmatch(header)
        assert r.json()["request_id"] == header, path


def test_two_failing_requests_get_independent_ids(client: TestClient) -> None:
    first = client.get("/test-only/missing-12940")
    second = client.get("/test-only/missing-12940")

    ids = [r.json()["request_id"] for r in (first, second)]
    assert ids == [first.headers["X-Request-Id"], second.headers["X-Request-Id"]]
    assert ids[0] != ids[1]


@pytest.mark.parametrize("inbound", ["has some spaces", "<script>x</script>", "a" * 200])
def test_an_invalid_inbound_id_never_reaches_the_body(client: TestClient, inbound: str) -> None:
    r = client.get("/test-only/missing-12940", headers={"X-Request-Id": inbound})

    body_id = r.json()["request_id"]
    assert body_id != inbound
    assert HEX32.fullmatch(body_id)
    assert body_id == r.headers["X-Request-Id"]


def test_a_well_formed_inbound_id_carries_into_the_body(client: TestClient) -> None:
    r = client.get("/test-only/missing-12940", headers={"X-Request-Id": "support-ticket-12940"})
    assert r.json()["request_id"] == "support-ticket-12940"


def test_no_id_is_current_outside_a_request() -> None:
    assert current_request_id() is None
