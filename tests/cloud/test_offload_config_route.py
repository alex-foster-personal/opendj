"""``GET /api/v1/offload/config``: whether cloud offload is set up, names only.

The packaged app passes no R2 credentials, so every offload click answered
503 and a "Missing required env vars" toast (the maintainer, Fri 13 Nov 2026). The menu
asks this route first and disables its items with a reason. The answer names
absent variables and must never carry a credential's value.

[if] the R2 variables are absent [then] the route says not configured and names them, never a value, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.cloud import credentials
from apps.cloud.config import REQUIRED_VARS
from apps.webui.server.routes import cloud_offload

pytestmark = pytest.mark.requirement("CLOUDSYNC-14960")

SECRET_LOOKING = "r2-value-that-must-never-be-echoed"


@pytest.fixture
def http(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    for name in REQUIRED_VARS:
        monkeypatch.delenv(name, raising=False)
    # OFFLOAD-16557: app settings and the Keychain resolve first; keep a dev box's own out.
    monkeypatch.setattr(credentials, "read_settings", dict)
    monkeypatch.setattr(credentials, "keychain_read", lambda _name: None)
    app = FastAPI()
    app.include_router(cloud_offload.router, prefix="/api/v1")
    with TestClient(app) as client:
        yield client


def test_absent_r2_variables_answer_not_configured_with_names_only(
    http: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the R2 variables are absent [then] configured is false and missing lists their names, with no values, [else stop]."""
    body = http.get("/api/v1/offload/config").json()
    assert body == {"configured": False, "missing": list(REQUIRED_VARS)}

    monkeypatch.setenv("R2_ACCOUNT_ID", SECRET_LOOKING)
    response = http.get("/api/v1/offload/config")
    assert response.status_code == 200
    assert response.json() == {"configured": False, "missing": ["R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"]}
    assert SECRET_LOOKING not in response.text, "if a credential value reaches the page, the route leaks it"


def test_present_r2_variables_answer_configured(http: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] every R2 variable is set [then] configured is true and nothing is missing, [else stop]."""
    for name in REQUIRED_VARS:
        monkeypatch.setenv(name, SECRET_LOOKING)
    response = http.get("/api/v1/offload/config")
    assert response.json() == {"configured": True, "missing": []}
    assert SECRET_LOOKING not in response.text
