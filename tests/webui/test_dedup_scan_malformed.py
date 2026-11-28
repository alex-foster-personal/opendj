"""Malformed POST /dedup/scan bodies answer 422 and start nothing (issue #12564, #15574).

[if] a malformed scan request starts a scan or answers 500 [then] these tests fail, [else stop].

Regression one-liners:
  - if an unknown basis, a wrong-typed basis or a list body starts a scan then broken
  - if a body that is not JSON answers 500 instead of 422 then broken
  - if a valid basis stops reaching the scan then broken
"""

from __future__ import annotations

from typing import Any

import pytest

from apps.dedup.service import LocalDedupService
from apps.webui.server.backend import InMemoryBackend

pytestmark = [pytest.mark.requirement("META-09")]

SCAN = "/api/v1/dedup/scan"


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every start_scan call the route makes, recorded instead of run."""
    calls: list[dict[str, Any]] = []

    def _record(self, **kwargs: Any) -> bool:
        calls.append(kwargs)
        return True

    monkeypatch.setattr(LocalDedupService, "start_scan", _record)
    return calls


@pytest.fixture
def app_client():
    from fastapi.testclient import TestClient

    from apps.webui.server.app import create_app

    app = create_app(
        backend=InMemoryBackend(),
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
    )
    with TestClient(app) as c:
        yield c


@pytest.mark.parametrize(
    "body", [{"basis": "audio"}, {"basis": 3}, []], ids=["unknown-basis", "int-basis", "list-body"]
)
def test_a_malformed_body_answers_422_and_starts_no_scan(app_client, started, body: object) -> None:
    """[if] the scan body has an unknown basis, an int basis or is a list [then] 422 and no scan starts, [else stop]."""
    resp = app_client.post(SCAN, json=body)
    assert resp.status_code == 422, resp.text
    assert started == []


def test_a_body_that_is_not_json_answers_422_not_500(app_client, started) -> None:
    """[if] the scan body is not JSON but says application/json [then] 422, not 500, and no scan starts, [else stop]."""
    resp = app_client.post(SCAN, content=b"{basis: tags", headers={"content-type": "application/json"})
    assert resp.status_code == 422, resp.text
    assert started == []


def test_a_valid_basis_reaches_the_scan(app_client, started) -> None:
    """[if] the scan body is basis tags [then] 202 and start_scan gets basis tags, [else stop]."""
    resp = app_client.post(SCAN, json={"basis": "tags"})
    assert resp.status_code == 202, resp.text
    assert len(started) == 1
    assert started[0]["basis"] == "tags"
