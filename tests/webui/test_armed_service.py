"""All three unarmed background services answer the same 503 shape (issue #9638).

[if] a service was never armed [then] its route answers 503 code+message, [else stop].
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.routes import ahead_analysis, coverage_drain, grid_phase_precompute
from apps.webui.server.routes.armed_service import armed_service

pytestmark = [
    pytest.mark.requirement("HEALTH-05"),
    pytest.mark.requirement("NATIVE-21"),
    pytest.mark.requirement("GRID-PHASE-9154"),
]


def _unarmed_client() -> TestClient:
    app = FastAPI()
    app.include_router(ahead_analysis.router, prefix="/api/v1")
    app.include_router(coverage_drain.router, prefix="/api/v1")
    app.include_router(grid_phase_precompute.router, prefix="/api/v1")
    return TestClient(app)


@pytest.mark.parametrize(
    ("path", "method", "expected_code", "expected_message"),
    [
        (
            "/api/v1/ahead-analysis/coverage",
            "GET",
            ahead_analysis.NOT_ARMED_CODE,
            "the ahead-analysis drain is not running here",
        ),
        (
            "/api/v1/coverage-drain/status",
            "GET",
            coverage_drain.NOT_ARMED_CODE,
            "the coverage auto-drain is not armed in this engine process",
        ),
        (
            "/api/v1/grid-phase-precompute",
            "GET",
            grid_phase_precompute.NOT_ARMED_CODE,
            "the grid-phase precompute is not armed in this engine process",
        ),
    ],
)
def test_unarmed_routes_answer_503(path: str, method: str, expected_code: str, expected_message: str) -> None:
    """[if] the daemon never armed a service [then] its route answers 503 with code and message, [else stop]."""
    client = _unarmed_client()
    response = client.request(method, path)
    assert response.status_code == 503
    assert response.json() == {"detail": {"code": expected_code, "message": expected_message}}


class _GridPhaseStub:
    class _Status:
        def as_dict(self) -> dict[str, str]:
            return {"state": "idle"}

    def status(self) -> _GridPhaseStub._Status:
        return self._Status()


def test_grid_phase_armed_returns_status() -> None:
    """[if] grid-phase precompute is armed [then] GET returns its status dict, [else stop]."""
    app = FastAPI()
    app.include_router(grid_phase_precompute.router, prefix="/api/v1")
    app.state.grid_phase_precompute = _GridPhaseStub()
    client = TestClient(app)
    response = client.get("/api/v1/grid-phase-precompute")
    assert response.status_code == 200
    assert response.json() == {"state": "idle"}


def test_armed_service_passes_through_falsy_non_none() -> None:
    """[if] app.state holds a non-None value [then] the lookup returns it even when falsy, [else stop]."""
    lookup = armed_service("x", code="C", message="M")
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(x=0)))
    assert lookup(request) == 0
