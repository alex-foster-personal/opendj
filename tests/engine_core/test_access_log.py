"""Regression coverage for uvicorn access log rate limiting."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse, Response, StreamingResponse
from fastapi.testclient import TestClient

from apps.engine_core.access_log import (
    ACCESS_LOG_MAX_LINES_PER_SECOND,
    ACCESS_LOG_REDACTED,
    ACCESS_LOG_SUSTAINED_SECONDS,
    AccessLogRateFilter,
    AccessLogRateGate,
    AccessLogRedactFilter,
    configure_access_log_sampling,
)
from apps.engine_core.warning_log import configure_warning_log
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend
from apps.webui.server.request_id import RequestIdMiddleware

COMPLETION_LOGGER = "uvicorn.error.request_completion"
COMPLETION_KEYS = {
    "event",
    "request_id",
    "method",
    "route",
    "status",
    "duration_ms",
    "build_version",
}


_COMPLETION_LOGGER_CHAIN = ("uvicorn", "uvicorn.error", COMPLETION_LOGGER)


@contextlib.contextmanager
def _completion_logging_reaches_caplog() -> Iterator[None]:
    """Hold the completion logger chain open to the root handler for one test.

    caplog listens on the root logger. Another test in the same process may leave
    `uvicorn.error` not propagating, disabled, or at a high level (uvicorn's own
    logging config does all three); the completion records would then never reach
    caplog and every count below would read 0.
    """
    loggers = [logging.getLogger(name) for name in _COMPLETION_LOGGER_CHAIN]
    saved = [(logger.propagate, logger.disabled, logger.level) for logger in loggers]
    for logger in loggers:
        logger.propagate = True
        logger.disabled = False
        logger.setLevel(logging.NOTSET)
    try:
        yield
    finally:
        for logger, (propagate, disabled, level) in zip(loggers, saved, strict=True):
            logger.propagate = propagate
            logger.disabled = disabled
            logger.setLevel(level)


@pytest.fixture(autouse=True)
def _completion_logging_open() -> Iterator[None]:
    with _completion_logging_reaches_caplog():
        yield


@pytest.fixture
def completion_app(tmp_path: Path) -> FastAPI:
    app = create_app(
        backend=InMemoryBackend(),
        bind_host="127.0.0.1",
        hostname="test-host",
        state_db_path=str(tmp_path / "state" / "state.db"),
        mount_frontend=False,
        version="test-build-1.2.3",
    )

    @app.get("/api/v1/test-only/items/{item_id}")
    def item(item_id: str) -> dict[str, str]:
        return {"item_id": item_id}

    @app.get("/api/v1/test-only/error")
    def error() -> None:
        raise HTTPException(status_code=418, detail="handled")

    @app.get("/api/v1/test-only/redirect")
    def redirect() -> RedirectResponse:
        return RedirectResponse("/api/v1/test-only/empty", status_code=307)

    @app.get("/api/v1/test-only/empty")
    def empty() -> Response:
        return Response(status_code=204)

    @app.get("/api/v1/test-only/validated")
    def validated(count: int) -> dict[str, int]:
        return {"count": count}

    @app.get("/api/v1/test-only/explicit-500")
    def explicit_500() -> Response:
        return Response("failed", status_code=500)

    @app.post("/api/v1/test-only/body")
    async def body(payload: dict[str, str]) -> dict[str, str]:
        return payload

    @app.get("/api/v1/test-only/boom")
    def boom() -> None:
        raise RuntimeError("should not be logged")

    @app.get("/api/v1/test-only/stream")
    async def stream() -> StreamingResponse:
        async def body() -> AsyncIterator[bytes]:
            yield b"first"
            yield b"second"

        return StreamingResponse(body(), media_type="text/plain")

    return app


def _scope(path: str, *, method: str = "GET", headers: list[tuple[bytes, bytes]] | None = None) -> dict:
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": headers or [(b"host", b"127.0.0.1")],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8000),
    }


async def _request_body() -> dict:
    return {"type": "http.request", "body": b"", "more_body": False}


def _completion_records(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for record in caplog.records:
        if record.name != COMPLETION_LOGGER:
            continue
        payload = json.loads(record.getMessage())
        if payload.get("event") == "http_request_completed":
            records.append(payload)
    return records


def test_access_log_mutes_sustained_flood_and_warns_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gate = AccessLogRateGate(
        max_lines_per_second=50,
        window_seconds=60,
    )
    threshold = ACCESS_LOG_MAX_LINES_PER_SECOND * ACCESS_LOG_SUSTAINED_SECONDS
    with caplog.at_level(logging.WARNING, logger="apps.engine_core.access_log"):
        for _ in range(threshold):
            assert gate.allow(now=30.0)
        assert not gate.allow(now=30.0)
    warnings = [rec.message for rec in caplog.records if rec.levelname == "WARNING" and "muted" in rec.message]
    assert len(warnings) == 1
    assert "lines/s" in warnings[0]


def test_access_log_allows_steady_low_rate() -> None:
    gate = AccessLogRateGate(max_lines_per_second=50, window_seconds=60)
    for second in range(2):
        for offset in range(10):
            assert gate.allow(now=float(second) + offset * 0.05)


def test_configure_access_log_sampling_attaches_to_uvicorn_access(
    tmp_path,
) -> None:
    uvicorn_error = logging.getLogger("uvicorn.error")
    uvicorn_error_propagate = uvicorn_error.propagate
    handler = configure_warning_log(tmp_path / "engine-warn.log", "boot-access")
    access_logger = logging.getLogger("uvicorn.access")
    try:
        configure_access_log_sampling()
        assert any(isinstance(f, AccessLogRateFilter) for f in access_logger.filters)
    finally:
        access_logger.filters = [filt for filt in access_logger.filters if not isinstance(filt, AccessLogRateFilter)]
        logging.getLogger().removeHandler(handler)
        uvicorn_error.removeHandler(handler)
        uvicorn_error.propagate = uvicorn_error_propagate


#: uvicorn's own access line: client, method, target with query, HTTP version, status.
UVICORN_ACCESS_FORMAT = '%s - "%s %s HTTP/%s" %d'
STABLE_ID = "3f9a0c4be1d2a7f6c5b4e3d2a1f0e9d8c7b6a5f4e3d2c1b0a9f8e7d6c5b4a3f2"


def _logged_access_line(caplog: pytest.LogCaptureFixture, target: str) -> str:
    """Log one request through the configured uvicorn access logger and return the line written."""
    access_logger = logging.getLogger("uvicorn.access")
    configure_access_log_sampling()
    try:
        with caplog.at_level(logging.INFO, logger="uvicorn.access"):
            access_logger.info(UVICORN_ACCESS_FORMAT, "127.0.0.1:50000", "GET", target, "1.1", 200)
    finally:
        access_logger.filters = [
            filt for filt in access_logger.filters if not isinstance(filt, (AccessLogRateFilter, AccessLogRedactFilter))
        ]
    lines = [rec.getMessage() for rec in caplog.records if rec.name == "uvicorn.access"]
    assert len(lines) == 1
    return lines[0]


@pytest.mark.requirement("PLATFORM-15872")
@pytest.mark.parametrize(
    ("target", "secret"),
    [
        ("/api/v1/spotify/callback?code=4f2Qx9RvT0kLm8&state=ok", "4f2Qx9RvT0kLm8"),
        ("/api/v1/stream/status?access_token=live-9dk3jf83kd93", "live-9dk3jf83kd93"),
        ("/api/v1/search?q=ghp_A1b2C3d4E5f6G7h8", "ghp_A1b2C3d4E5f6G7h8"),
    ],
    ids=["oauth-code", "named-token", "token-shaped-value"],
)
def test_access_log_redacts_a_token_shaped_query_value(
    caplog: pytest.LogCaptureFixture, target: str, secret: str
) -> None:
    """[if] a request carries a token-shaped or credential-named query value [then] the access line omits it, [else stop]."""
    line = _logged_access_line(caplog, target)
    assert secret not in line
    assert ACCESS_LOG_REDACTED in line
    assert target.split("?", maxsplit=1)[0] in line


@pytest.mark.requirement("PLATFORM-15872")
def test_access_log_keeps_an_ordinary_query_value(caplog: pytest.LogCaptureFixture) -> None:
    """[if] a request carries only ordinary query values [then] the access line keeps them unchanged, [else stop]."""
    target = "/api/v1/tracks?limit=30&key=8A&author=Bonobo&sort=bpm&state=ok"
    line = _logged_access_line(caplog, target)
    assert line == f'127.0.0.1:50000 - "GET {target} HTTP/1.1" 200'


@pytest.mark.requirement("PLATFORM-15872")
def test_access_log_keeps_a_stable_resource_id_in_the_route(caplog: pytest.LogCaptureFixture) -> None:
    """[if] a route carries a stable resource id and a token query [then] the id stays and only the token goes, [else stop]."""
    line = _logged_access_line(caplog, f"/api/v1/tracks/{STABLE_ID}/waveform?stable_id={STABLE_ID}&token=s3cr3tvalue")
    assert line == (
        f'127.0.0.1:50000 - "GET /api/v1/tracks/{STABLE_ID}/waveform'
        f'?stable_id={STABLE_ID}&token={ACCESS_LOG_REDACTED} HTTP/1.1" 200'
    )


def test_completed_api_responses_emit_correlated_structured_records(
    completion_app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] an API response completes [then] one safe correlated event is logged, [else stop]."""
    with (
        caplog.at_level(logging.INFO, logger=COMPLETION_LOGGER),
        TestClient(completion_app, raise_server_exceptions=False) as client,
    ):
        response = client.get(
            "/api/v1/test-only/items/private-value?token=sk-abcdefghijklmnop",
            headers={"X-Request-Id": "ordinary-request-1"},
        )

    records = _completion_records(caplog)
    assert len(records) == 1
    record = records[0]
    assert set(record) == COMPLETION_KEYS
    assert record["event"] == "http_request_completed"
    assert record["request_id"] == "ordinary-request-1"
    assert response.headers["X-Request-Id"] == record["request_id"]
    assert record["method"] == "GET"
    assert record["route"] == "/api/v1/test-only/items/{item_id}"
    assert record["status"] == 200
    assert isinstance(record["duration_ms"], (int, float))
    assert record["duration_ms"] >= 0
    assert record["build_version"] == "test-build-1.2.3"
    assert "private-value" not in json.dumps(record)
    assert "sk-abcdefghijklmnop" not in json.dumps(record)


@pytest.mark.parametrize(
    ("path", "status", "route"),
    [
        ("/api/v1/test-only/redirect", 307, "/api/v1/test-only/redirect"),
        ("/api/v1/test-only/empty", 204, "/api/v1/test-only/empty"),
        ("/api/v1/test-only/items/template-value?query=secret", 200, "/api/v1/test-only/items/{item_id}"),
    ],
)
def test_completion_schema_covers_response_variants(
    completion_app: FastAPI,
    caplog: pytest.LogCaptureFixture,
    path: str,
    status: int,
    route: str,
) -> None:
    with caplog.at_level(logging.INFO, logger=COMPLETION_LOGGER), TestClient(completion_app) as client:
        response = client.get(path, follow_redirects=False)

    records = _completion_records(caplog)
    assert response.status_code == status
    assert len(records) == 1
    record = records[0]
    assert set(record) == COMPLETION_KEYS
    assert isinstance(record["event"], str)
    assert isinstance(record["request_id"], str)
    assert isinstance(record["method"], str)
    assert isinstance(record["route"], str)
    assert isinstance(record["status"], int)
    assert isinstance(record["duration_ms"], (int, float))
    assert record["duration_ms"] >= 0
    assert record["route"] == route
    assert record["status"] == status
    assert record["build_version"] == "test-build-1.2.3"
    assert response.headers["X-Request-Id"] == record["request_id"]
    assert "template-value" not in json.dumps(record)
    assert "secret" not in json.dumps(record)


def test_telemetry_metrics_endpoint_keeps_its_real_route_template(
    completion_app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] telemetry metrics accepts a batch [then] its completion uses the registered route, [else stop]."""
    with caplog.at_level(logging.INFO, logger=COMPLETION_LOGGER), TestClient(completion_app) as client:
        response = client.post(
            "/api/v1/telemetry/metrics",
            json={"origin": "browser", "samples": []},
        )

    records = _completion_records(caplog)
    assert response.status_code == 202
    assert len(records) == 1
    assert records[0]["route"] == "/api/v1/telemetry/metrics"
    assert records[0]["status"] == 202


def test_error_and_unmatched_api_responses_emit_once(completion_app: FastAPI, caplog: pytest.LogCaptureFixture) -> None:
    """[if] an API response errors [then] its actual status is logged once, [else stop]."""
    with (
        caplog.at_level(logging.INFO, logger=COMPLETION_LOGGER),
        TestClient(completion_app, raise_server_exceptions=False) as client,
    ):
        handled = client.get("/api/v1/test-only/error")
        unmatched = client.get("/api/v1/test-only/missing")
        raised = client.get("/api/v1/test-only/boom")
    records = _completion_records(caplog)

    assert [response.status_code for response in (handled, unmatched, raised)] == [418, 404, 500]
    assert len(records) == 3
    assert [(record["status"], record["route"]) for record in records] == [
        (418, "/api/v1/test-only/error"),
        (404, "unmatched"),
        (500, "/api/v1/test-only/boom"),
    ]
    assert all(
        response.headers["X-Request-Id"] == record["request_id"]
        for response, record in zip((handled, unmatched, raised), records, strict=True)
    )


def test_completion_covers_validation_explicit_500_and_guard_refusal(
    completion_app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    with (
        caplog.at_level(logging.INFO, logger=COMPLETION_LOGGER),
        TestClient(completion_app, raise_server_exceptions=False) as client,
    ):
        validation = client.get("/api/v1/test-only/validated?count=not-an-int")
        explicit = client.get("/api/v1/test-only/explicit-500")
        refused = client.get("/api/v1/test-only/items/value", headers={"host": "evil.test"})

    records = _completion_records(caplog)
    assert [response.status_code for response in (validation, explicit, refused)] == [422, 500, 403]
    assert len(records) == 3
    assert [(record["status"], record["route"]) for record in records] == [
        (422, "/api/v1/test-only/validated"),
        (500, "/api/v1/test-only/explicit-500"),
        (403, "unmatched"),
    ]
    assert all(
        response.headers["X-Request-Id"] == record["request_id"]
        for response, record in zip((validation, explicit, refused), records, strict=True)
    )


@pytest.mark.parametrize(
    "request_kwargs",
    [
        {"params": {"token": "sk-query-secret"}},
        {"headers": {"Authorization": "Bearer sk-header-secret", "Cookie": "session=sk-cookie-secret"}},
        {"json": {"secret": "sk-body-secret"}},
    ],
    ids=["query", "headers", "body"],
)
def test_completion_records_never_retain_credential_input(
    completion_app: FastAPI,
    caplog: pytest.LogCaptureFixture,
    request_kwargs: dict[str, object],
) -> None:
    with caplog.at_level(logging.INFO), TestClient(completion_app, raise_server_exceptions=False) as client:
        if "json" in request_kwargs:
            response = client.post("/api/v1/test-only/body", **request_kwargs)
        else:
            response = client.get("/api/v1/test-only/items/secret-path", **request_kwargs)
        client.get("/api/v1/test-only/items/sk-path-secret")
        client.get("/api/v1/test-only/unmatched/sk-unmatched-secret")

    assert response.status_code == 200
    records = _completion_records(caplog)
    assert len(records) == 3
    completion_records = [record for record in caplog.records if record.name == COMPLETION_LOGGER]
    messages = [record.getMessage() for record in completion_records]
    arguments = [argument for record in completion_records for argument in record.args]
    for secret in (
        "sk-query-secret",
        "sk-header-secret",
        "sk-cookie-secret",
        "sk-body-secret",
        "sk-path-secret",
        "sk-unmatched-secret",
    ):
        assert all(secret not in message for message in messages)
        assert secret not in arguments


def test_generated_and_overlapping_request_ids_are_distinct_and_isolated(
    completion_app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    async def run() -> tuple[httpx.Response, httpx.Response]:
        transport = httpx.ASGITransport(app=completion_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            return await asyncio.gather(
                client.get("/api/v1/test-only/items/first"),
                client.get("/api/v1/test-only/items/second"),
            )

    with caplog.at_level(logging.INFO, logger=COMPLETION_LOGGER):
        first, second = asyncio.run(run())

    records = _completion_records(caplog)
    ids = {record["request_id"] for record in records}
    assert first.status_code == second.status_code == 200
    assert first.headers["X-Request-Id"] != second.headers["X-Request-Id"]
    assert ids == {first.headers["X-Request-Id"], second.headers["X-Request-Id"]}


def test_token_shaped_request_id_is_replaced_and_never_logged(
    completion_app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] a request id is token-shaped [then] it is replaced before logging, [else stop]."""
    secret = "sk-abcdefghijklmnop"
    with caplog.at_level(logging.INFO), TestClient(completion_app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/test-only/boom", headers={"X-Request-Id": secret})

    records = _completion_records(caplog)
    assert response.status_code == 500
    assert len(records) == 1
    assert records[0]["request_id"] == response.headers["X-Request-Id"]
    assert records[0]["request_id"] != secret
    assert secret not in "\n".join(record.getMessage() for record in caplog.records)


def test_stream_completion_waits_for_the_final_body(completion_app: FastAPI, caplog: pytest.LogCaptureFixture) -> None:
    first_body = asyncio.Event()
    release_second = asyncio.Event()
    sent: list[dict] = []

    async def receive() -> dict:
        await asyncio.Event().wait()
        raise AssertionError("stream receive should be cancelled after the body completes")

    async def send(message: dict) -> None:
        sent.append(message)
        if message["type"] == "http.response.body" and message["body"] == b"first":
            first_body.set()
            await release_second.wait()

    async def run() -> None:
        task = asyncio.create_task(completion_app(_scope("/api/v1/test-only/stream"), receive, send))
        await asyncio.wait_for(first_body.wait(), timeout=2)
        await asyncio.sleep(0.05)
        assert not _completion_records(caplog)
        release_second.set()
        await asyncio.wait_for(task, timeout=2)

    with caplog.at_level(logging.INFO, logger=COMPLETION_LOGGER):
        started = time.perf_counter()
        asyncio.run(run())
    elapsed_ms = (time.perf_counter() - started) * 1000

    records = _completion_records(caplog)
    assert [message["body"] for message in sent if message["type"] == "http.response.body"] == [
        b"first",
        b"second",
        b"",
    ]
    assert len(records) == 1
    assert records[0]["status"] == 200
    assert records[0]["duration_ms"] >= 30
    assert records[0]["duration_ms"] <= elapsed_ms + 100
    start = next(message for message in sent if message["type"] == "http.response.start")
    assert any(header[0].lower() == b"server-timing" for header in start["headers"])


def test_failed_final_send_does_not_emit_completion(completion_app: FastAPI, caplog: pytest.LogCaptureFixture) -> None:
    sent: list[dict] = []

    async def receive() -> dict:
        return await _request_body()

    async def send(message: dict) -> None:
        sent.append(message)
        if message["type"] == "http.response.body":
            raise OSError("client disconnected")

    with caplog.at_level(logging.INFO, logger=COMPLETION_LOGGER), pytest.raises(OSError, match="client disconnected"):
        asyncio.run(completion_app(_scope("/api/v1/test-only/items/value"), receive, send))

    assert any(message["type"] == "http.response.body" for message in sent)
    assert _completion_records(caplog) == []


def test_non_api_and_non_http_scopes_do_not_emit_completion(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sent: list[dict] = []

    async def receive() -> dict:
        return await _request_body()

    async def send(message: dict) -> None:
        sent.append(message)

    async def run() -> None:
        async def passthrough(scope: dict, receive, send) -> None:
            if scope["type"] == "http":
                await send({"type": "http.response.start", "status": 204, "headers": []})
                await send({"type": "http.response.body", "body": b""})

        middleware = RequestIdMiddleware(passthrough)
        await middleware(_scope("/not-api"), receive, send)
        await middleware({"type": "lifespan", "asgi": {"version": "3.0"}}, receive, send)
        await middleware({"type": "websocket", "asgi": {"version": "3.0"}}, receive, send)

    with caplog.at_level(logging.INFO, logger=COMPLETION_LOGGER):
        asyncio.run(run())

    assert _completion_records(caplog) == []
    assert sent[0]["type"] == "http.response.start"


def test_configured_engine_handler_delivers_completion_at_info_with_access_sampling(
    completion_app: FastAPI, tmp_path: Path
) -> None:
    warning_logger = logging.getLogger("uvicorn.error")
    completion_logger = logging.getLogger(COMPLETION_LOGGER)
    root = logging.getLogger()
    old_warning_level = warning_logger.level
    old_completion_level = completion_logger.level
    old_propagate = warning_logger.propagate
    old_filters = list(logging.getLogger("uvicorn.access").filters)
    handler = configure_warning_log(tmp_path / "engine-warn.log", "test-boot")
    try:
        warning_logger.setLevel(logging.INFO)
        completion_logger.setLevel(logging.NOTSET)
        configure_access_log_sampling()
        with TestClient(completion_app) as client:
            response = client.get("/api/v1/test-only/items/value")
        assert response.status_code == 200
        lines = (tmp_path / "engine-warn.log").read_text(encoding="utf-8").splitlines()
        entries = [json.loads(line) for line in lines]
        payloads = [json.loads(entry["message"]) for entry in entries if entry["logger"] == COMPLETION_LOGGER]
        assert len(payloads) == 1
        assert payloads[0]["request_id"] == response.headers["X-Request-Id"]
    finally:
        root.removeHandler(handler)
        warning_logger.removeHandler(handler)
        warning_logger.setLevel(old_warning_level)
        warning_logger.propagate = old_propagate
        completion_logger.setLevel(old_completion_level)
        logging.getLogger("uvicorn.access").filters = old_filters


def test_completion_records_survive_leaked_uvicorn_logger_state(
    completion_app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] another test left uvicorn.error closed to the root handler [then] completion records still reach caplog, [else stop]."""
    uvicorn_error = logging.getLogger("uvicorn.error")
    saved = (uvicorn_error.propagate, uvicorn_error.disabled, uvicorn_error.level)
    uvicorn_error.propagate = False
    uvicorn_error.disabled = True
    uvicorn_error.setLevel(logging.CRITICAL)
    try:
        with (
            _completion_logging_reaches_caplog(),
            caplog.at_level(logging.INFO),
            TestClient(completion_app, raise_server_exceptions=False) as client,
        ):
            client.get("/api/v1/test-only/items/abc")
        assert len(_completion_records(caplog)) == 1
        assert (uvicorn_error.propagate, uvicorn_error.disabled, uvicorn_error.level) == (False, True, logging.CRITICAL)
    finally:
        uvicorn_error.propagate, uvicorn_error.disabled = saved[0], saved[1]
        uvicorn_error.setLevel(saved[2])
