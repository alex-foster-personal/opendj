"""Shell navigate allows /lighting like /performance (#11803, agent parity).

[if] the allowlist refuses /lighting, admits a look-alike, or changes /performance [then] agents cannot open lighting safely, [else stop].
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.routes.shell import router as shell_router
from apps.webui.server.shell_navigate import validate_shell_route

pytestmark = pytest.mark.requirement("AGENT-15909")


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(shell_router, prefix="/api/v1")
    return TestClient(app)


@pytest.mark.parametrize("route", ["/lighting", "/lighting/overrides"])
def test_lighting_and_its_subpaths_are_accepted(route: str) -> None:
    """[if] /lighting or a subpath is posted [then] it comes back unchanged and the POST answers accepted, [else stop]."""
    assert validate_shell_route(route) == route
    with _client() as client:
        response = client.post("/api/v1/shell/navigate", json={"route": route})
    assert response.status_code == 202, response.text
    assert (response.json()["accepted"], response.json()["route"]) == (True, route)


@pytest.mark.parametrize("route", ["/lighting-extra", "/lightingx", "//lighting"])
def test_look_alikes_are_refused_naming_both_pages(route: str) -> None:
    """[if] the route is /lighting-extra, /lightingx or //lighting [then] it is refused, naming /performance and /lighting, [else stop]."""
    with pytest.raises(ValueError, match="/performance or /lighting"):
        validate_shell_route(route)
    with _client() as client:
        response = client.post("/api/v1/shell/navigate", json={"route": route})
    assert response.status_code == 422
    assert "/performance" in response.json()["detail"]
    assert "/lighting" in response.json()["detail"]


@pytest.mark.parametrize("route", ["/performance", "/performance/x"])
def test_performance_is_accepted_as_before(route: str) -> None:
    """[if] the route is /performance or /performance/x [then] it is accepted exactly as today, [else stop]."""
    assert validate_shell_route(route) == route
    with _client() as client:
        response = client.post("/api/v1/shell/navigate", json={"route": route})
    assert response.status_code == 202
    assert response.json()["route"] == route
