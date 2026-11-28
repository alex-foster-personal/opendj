"""#12941: shared API errors must not leak paths, tokens, SQL, or tracebacks.

[if] a shared error body leaks a path, token, SQL detail, or traceback [then] fail, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.app import create_app
from apps.webui.server.backend import BackendError, InMemoryBackend, NotFoundError
from apps.webui.server.errors import PROBLEM_DETAILS_MEDIA_TYPE

pytestmark = pytest.mark.requirement("PLATFORM-16385")

_TOKEN_CANARY = "error-redact-token-canary-12941-wire"
_SQL_CANARY_TABLE = "redact_canary_12941"


@pytest.fixture
def app() -> FastAPI:
    return create_app(backend=InMemoryBackend(), bind_host="127.0.0.1", hostname="test-host", mount_frontend=False)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def _register_not_found(app: FastAPI, message: str) -> None:
    def _raise() -> None:
        raise NotFoundError(message)

    path = f"/test-only/not-found-redact-{abs(hash(message)) % 10_000_000}"
    app.add_api_route(path, _raise, methods=["GET"])


def _register_backend_error(app: FastAPI, message: str) -> None:
    def _raise() -> None:
        raise BackendError(message)

    path = f"/test-only/backend-redact-{abs(hash(message)) % 10_000_000}"
    app.add_api_route(path, _raise, methods=["GET"])


def test_error_wire_omits_filesystem_paths(app: FastAPI, client: TestClient, tmp_path: Path) -> None:
    """[if] an exception message includes a path [then] wire JSON omits it, [else stop]."""
    secret = tmp_path / "secret.mp3"
    message = f"missing track at {secret}"
    _register_not_found(app, message)
    path = f"/test-only/not-found-redact-{abs(hash(message)) % 10_000_000}"

    resp = client.get(path)
    assert resp.status_code == 404
    assert resp.headers["content-type"].startswith(PROBLEM_DETAILS_MEDIA_TYPE)
    body = resp.json()
    wire = resp.text
    assert str(secret) not in wire
    assert str(tmp_path) not in wire
    assert str(secret) not in body["message"]
    assert str(secret) not in body["detail"]


def test_error_wire_omits_token_shaped_values(app: FastAPI, client: TestClient) -> None:
    """[if] an exception message includes a token shape [then] wire JSON omits it, [else stop]."""
    message = f"auth failed bearer {_TOKEN_CANARY}"
    _register_backend_error(app, message)
    path = f"/test-only/backend-redact-{abs(hash(message)) % 10_000_000}"

    resp = client.get(path)
    assert resp.status_code == 422
    wire = resp.text
    body = resp.json()
    assert _TOKEN_CANARY not in wire
    assert _TOKEN_CANARY not in body["message"]
    assert _TOKEN_CANARY not in body["detail"]


def test_error_wire_omits_sql_implementation_detail(app: FastAPI, client: TestClient) -> None:
    """[if] an exception message includes SQL detail [then] wire JSON omits it, [else stop]."""
    message = f"sqlite3.OperationalError: no such table: {_SQL_CANARY_TABLE}"
    _register_not_found(app, message)
    path = f"/test-only/not-found-redact-{abs(hash(message)) % 10_000_000}"

    resp = client.get(path)
    assert resp.status_code == 404
    wire = resp.text
    body = resp.json()
    assert _SQL_CANARY_TABLE not in wire
    assert "sqlite3" not in wire.lower()
    assert _SQL_CANARY_TABLE not in body["message"]
    assert _SQL_CANARY_TABLE not in body["detail"]


def test_error_wire_omits_traceback_text(app: FastAPI, client: TestClient) -> None:
    """[if] an exception message includes traceback text [then] wire JSON omits it, [else stop]."""
    message = "Traceback (most recent call last):\n  File x\nRuntimeError: boom"
    _register_backend_error(app, message)
    path = f"/test-only/backend-redact-{abs(hash(message)) % 10_000_000}"

    resp = client.get(path)
    assert resp.status_code == 422
    assert "Traceback" not in resp.text
    assert resp.json()["message"] == "An internal error occurred."
