"""Failure-path controls for :mod:`apps.sync_hub.sync_timing`."""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from apps.sync_hub import client
from apps.sync_hub.sync_timing import last_failure
from apps.sync_hub.transport import HttpTransport, SyncTransportError
from tests.cloudsync.enrollment_transport import TestClientTransport

_FAILURE_TIMING_FORMAT = (
    "cloudsync sync failed timings hello_s=%.6f push_s=%.6f pull_s=%.6f "
    "digest_s=%.6f local_digest_s=%.6f preview_s=%.6f total_s=%.6f"
)
_FAILURE_DELAY_S = 0.03


@pytest.fixture(autouse=True)
def _no_hub_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """``MDT_IS_HUB`` from the developer's shell must not steer these tests."""
    monkeypatch.delenv("MDT_IS_HUB", raising=False)


class _FailingHelloTransport:
    """Transport dependency that raises one pre-created error during hello."""

    __test__ = False

    def __init__(self, error: SyncTransportError, *, delay_s: float = 0.0) -> None:
        self.error = error
        self.delay_s = delay_s

    def post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        assert path.endswith("/hello")
        if self.delay_s:
            time.sleep(self.delay_s)
        raise self.error

    def get(self, path: str, params: Mapping[str, str | Sequence[str]]) -> dict[str, Any]:
        raise AssertionError(f"unexpected GET {path}")


@pytest.fixture
def failing_http_server() -> Iterator[tuple[str, list[str]]]:
    """A disposable loopback server that returns a delayed real HTTP 503."""
    requests: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            requests.append(self.path)
            time.sleep(_FAILURE_DELAY_S)
            response = b'{"detail":"synthetic failing hub"}'
            self.send_response(HTTPStatus.SERVICE_UNAVAILABLE)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}", requests
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        assert not thread.is_alive()


def _failure(spoke_a: Path, error: SyncTransportError, *, delay_s: float = 0.0) -> Any:
    return client.run_sync(
        spoke_a,
        "http://synthetic-hub.invalid/with-secret-token",
        transport=_FailingHelloTransport(error, delay_s=delay_s),
        name="synthetic-machine-secret",
    )


@pytest.mark.requirement("PERF-CAPTURE-01")
def test_failed_hello_propagates_and_records_elapsed_phases(spoke_a: Path) -> None:
    """[if] hello raises [then] the same error and phase timing remain, [else stop]."""
    error = SyncTransportError(
        "https://hub.invalid/secret-token failed for machine-secret",
        status_code=503,
        code="SYNTHETIC_FAILURE",
    )

    with pytest.raises(SyncTransportError) as raised:
        _failure(spoke_a, error, delay_s=_FAILURE_DELAY_S)

    assert raised.value is error
    assert raised.value.args == error.args
    assert raised.value.status_code == error.status_code == 503
    assert raised.value.code == error.code == "SYNTHETIC_FAILURE"
    record = last_failure()
    assert record is not None
    assert record.hello_s >= _FAILURE_DELAY_S
    assert record.total_s >= record.hello_s
    assert record.push_s == 0.0
    assert record.pull_s == 0.0
    assert record.digest_s == 0.0
    assert record.local_digest_s == 0.0
    assert record.preview_s == 0.0
    assert {field.name for field in record.__dataclass_fields__.values()} == {
        "hello_s",
        "push_s",
        "pull_s",
        "digest_s",
        "local_digest_s",
        "preview_s",
        "total_s",
    }
    assert not hasattr(record, "kind")


@pytest.mark.requirement("PERF-CAPTURE-01")
def test_failed_timing_log_contains_only_numeric_phases(spoke_a: Path, caplog: pytest.LogCaptureFixture) -> None:
    """[if] hello fails [then] its timing log has no secrets or exception, [else stop]."""
    sentinels = (
        "https://hub.invalid/secret-url",
        "secret-token",
        "machine-secret",
    )
    error = SyncTransportError(" ".join(sentinels), status_code=503)
    caplog.set_level(logging.INFO, logger="apps.sync_hub.client")

    with pytest.raises(SyncTransportError):
        _failure(spoke_a, error)

    records = [record for record in caplog.records if record.msg == _FAILURE_TIMING_FORMAT]
    assert len(records) == 1
    record = records[0]
    assert len(record.args) == 7
    assert all(isinstance(value, float) and math.isfinite(value) and value >= 0.0 for value in record.args)
    failure = last_failure()
    assert failure is not None
    assert tuple(record.args) == (
        failure.hello_s,
        failure.push_s,
        failure.pull_s,
        failure.digest_s,
        failure.local_digest_s,
        failure.preview_s,
        failure.total_s,
    )
    assert record.exc_info is None
    assert record.exc_text is None
    assert record.stack_info is None
    message = record.getMessage()
    assert all(sentinel not in message for sentinel in sentinels)
    assert all(sentinel not in repr(last_failure()) for sentinel in sentinels)


@pytest.mark.requirement("PERF-CAPTURE-01")
def test_real_http_503_records_hello_failure(spoke_a: Path, failing_http_server: tuple[str, list[str]]) -> None:
    """[if] the hub answers hello with 503 [then] HTTP failure timing is retained, [else stop]."""
    url, requests = failing_http_server

    with pytest.raises(SyncTransportError) as raised:
        client.run_sync(
            spoke_a,
            url,
            transport=HttpTransport(url, timeout_s=1.0, push_timeout_s=1.0),
            name="synthetic-machine",
        )

    assert raised.value.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert requests == ["/api/v1/sync/hello"]
    record = last_failure()
    assert record is not None
    assert record.hello_s >= _FAILURE_DELAY_S
    assert record.total_s >= record.hello_s


@pytest.mark.requirement("PERF-CAPTURE-01")
def test_success_preserves_previous_failure_record(
    spoke_a: Path, hub: TestClientTransport, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] failure then success [then] both timings remain, [else stop]."""
    error = SyncTransportError("synthetic failure", status_code=503)
    caplog.set_level(logging.INFO, logger="apps.sync_hub.client")
    with pytest.raises(SyncTransportError):
        _failure(spoke_a, error)
    saved = last_failure()
    assert saved is not None

    caplog.clear()
    first = client.run_sync(spoke_a, "http://hub.invalid", transport=hub, name="spoke-a")
    second = client.run_sync(spoke_a, "http://hub.invalid", transport=hub, name="spoke-a")

    assert last_failure() is saved
    assert first.timings is not None
    assert first.timings.kind == "first"
    assert second.timings is not None
    assert second.timings.kind == "noop"
    for timings in (first.timings, second.timings):
        values = (
            timings.hello_s,
            timings.push_s,
            timings.pull_s,
            timings.digest_s,
            timings.local_digest_s,
            timings.total_s,
        )
        assert all(math.isfinite(value) and value >= 0.0 for value in values)
    assert not any(record.msg == _FAILURE_TIMING_FORMAT for record in caplog.records)
