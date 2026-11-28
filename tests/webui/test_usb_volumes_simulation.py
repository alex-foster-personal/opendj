"""USB simulation env gate and OpenAPI contract pins."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from apps.webui.server.routes import usb_volumes_sim as sim_mod
from tests.webui.usb_volumes_test_support import _make_app

pytest_plugins = ["tests.webui.usb_volumes_test_support"]

# ----- simulation gate ----------------------------------------------------


@pytest.mark.parametrize("raw", ["", "0"])
def test_simulation_gate_off_values(raw: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MDT_USB_SIMULATION", raw)
    assert sim_mod.simulation_enabled() is False


def test_simulation_gate_rejects_typos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MDT_USB_SIMULATION", "true")
    with pytest.raises(ValueError, match="MDT_USB_SIMULATION"):
        sim_mod.simulation_enabled()


def test_gated_app_registers_simulation_and_read_only_usb_contracts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _make_app(simulation=True, monkeypatch=monkeypatch).openapi()["paths"]

    assert "/api/v1/usb/volumes" in paths
    assert {"get", "post"} <= paths["/api/v1/usb/volumes"].keys()
    assert "/api/v1/usb/volumes/events" in paths


def test_production_app_excludes_usb_simulation_post(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _make_app(simulation=False, monkeypatch=monkeypatch)
    paths = app.openapi()["paths"]

    assert set(paths["/api/v1/usb/volumes"]) == {"get"}
    assert "/api/v1/usb/volumes/events" in paths
    with TestClient(app) as production_client:
        response = production_client.post(
            "/api/v1/usb/volumes",
            json={"name": "UNSAFE PRODUCTION SIMULATION"},
        )
    assert response.status_code == 405
