"""Volume health JSON and lock refusal."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.webui.server.routes import usb_volumes as usb_mod
from apps.webui.server.routes.usb_volumes import UsbDiscovery
from tests.webui.usb_volumes_test_support import client  # noqa: F401  (pytest fixture)

pytest_plugins = ["tests.webui.usb_volumes_test_support"]

pytestmark = pytest.mark.rb_parity


@pytest.mark.requirement("USB-12008")
def test_get_volume_health_returns_per_class_json(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] GET health for a mounted volume [then] JSON has per-class pass/fail, [else stop]."""
    mount = tmp_path / "GIG-A"
    pioneer = mount / "PIONEER" / "rekordbox"
    pioneer.mkdir(parents=True)
    (pioneer / "export.pdb").write_bytes(b"pdb")
    vol_id = "vol:00000000-0000-0000-0000-00000000AA01"
    listed = usb_mod.UsbVolume(
        id=vol_id,
        name="GIG-A",
        mount_path=str(mount),
        kind="rekordbox",
        role="usb_stick",
    )
    discovery = UsbDiscovery(volumes_root=tmp_path, diskutil_command="/bin/true")
    monkeypatch.setattr(usb_mod, "_system_discovery", lambda **_: discovery)
    monkeypatch.setattr(usb_mod, "_scan_volumes", lambda **_: [listed])
    response = client.get(f"/api/v1/usb/volumes/{vol_id}/health")
    assert response.status_code == 200
    body = response.json()
    assert body["volume_id"] == vol_id
    assert body["rules_version"] == "v0"
    assert len(body["deck_classes"]) == 3
    assert all("ok" in item and "deck_class" in item for item in body["deck_classes"])


@pytest.mark.requirement("USB-12008")
def test_get_volume_health_refuses_while_volume_lock_held(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] usb-export holds the stick [then] health is 409 and never scans, [else stop]."""
    from apps.webui.server.routes import usb_volume_lock

    mount = tmp_path / "GIG-A"
    mount.mkdir()
    vol_id = "vol:00000000-0000-0000-0000-00000000AA02"
    listed = usb_mod.UsbVolume(
        id=vol_id,
        name="GIG-A",
        mount_path=str(mount),
        kind="music",
        role="usb_stick",
    )
    discovery = UsbDiscovery(volumes_root=tmp_path, diskutil_command="/bin/true")
    monkeypatch.setattr(usb_mod, "_system_discovery", lambda **_: discovery)
    monkeypatch.setattr(usb_mod, "_scan_volumes", lambda **_: [listed])

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("scan must not run while the volume lock is held")

    monkeypatch.setattr(usb_mod, "evaluate_volume_health", _boom)
    with usb_volume_lock.volume_operation(mount):
        response = client.get(f"/api/v1/usb/volumes/{vol_id}/health")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "usb_volume_busy"
