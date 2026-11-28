"""Agentic check / fix routes: read-only, refused while held, fix warning-gated (#11168).

[if] a route runs the check while the stick is held or fixes without the warning [then] fail, [else stop].
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.sync.usb.pioneer import agent_check
from apps.webui.server.routes import usb_volume_lock
from apps.webui.server.routes import usb_volumes as usb_mod
from apps.webui.server.routes.usb_volumes import UsbDiscovery
from tests.webui.app_fixtures import client_fixture  # noqa: F401  (pytest fixtures)

pytest_plugins = ["tests.webui.usb_volumes_test_support"]

pytestmark = pytest.mark.requirement("USB-16845")

_VOL_ID = "vol:00000000-0000-0000-0000-00000000AC01"
_REPLY = {
    "summary": "stick looks consistent",
    "findings": [{"severity": "info", "message": "export.pdb present", "path": "PIONEER/rekordbox/export.pdb"}],
    "fix_suggestions": ["Re-export to add exportLibrary.db"],
}
_CHECK = "/api/v1/usb-export/agent-check"
_FIX = "/api/v1/usb-export/agent-fix"


@pytest.fixture
def stick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    mount = tmp_path / "GIG-A"
    rekordbox = mount / "PIONEER" / "rekordbox"
    rekordbox.mkdir(parents=True)
    (rekordbox / "export.pdb").write_bytes(b"pdb")
    listed = usb_mod.UsbVolume(id=_VOL_ID, name="GIG-A", mount_path=str(mount), kind="rekordbox", role="usb_stick")
    discovery = UsbDiscovery(volumes_root=tmp_path, diskutil_command="/bin/true")
    monkeypatch.setattr(usb_mod, "_system_discovery", lambda **_: discovery)
    monkeypatch.setattr(usb_mod, "_scan_volumes", lambda **_: [listed])
    return mount


@pytest.fixture
def chat_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake_chat(**kwargs: Any) -> tuple[dict[str, Any], str]:
        calls.append(kwargs)
        return _REPLY, "grok-test"

    monkeypatch.setenv("XAI_API_KEY", "test-key")
    monkeypatch.setattr(agent_check, "_grok_with_web", fake_chat)
    return calls


def _check_body(client: TestClient) -> dict[str, Any]:
    response = client.post(_CHECK, json={"volume_id": _VOL_ID})
    assert response.status_code == 200, response.text
    return response.json()


def test_check_returns_a_read_only_report_with_fix_available_when_idle(
    client: TestClient, stick: Path, chat_calls: list[dict[str, Any]]
) -> None:
    """[if] check finishes [then] fail if the report is missing, not read-only, or fix availability is unknown, [else stop]."""
    body = _check_body(client)
    assert body["read_only"] is True
    assert body["mode"] == "check"
    assert body["skill"] == "usb-import-export"
    assert body["findings"][0]["severity"] == "info"
    assert body["fix_available"] is True
    assert len(chat_calls) == 1


@pytest.mark.parametrize("hold", [usb_volume_lock.volume_operation, usb_volume_lock.eject_operation])
def test_check_is_refused_and_fix_disabled_while_export_or_eject_holds_the_stick(
    client: TestClient, stick: Path, chat_calls: list[dict[str, Any]], hold: Any
) -> None:
    """[if] export or eject holds the volume [then] fail if the check runs or the fix is allowed, [else stop]."""
    with hold(stick):
        response = client.post(_CHECK, json={"volume_id": _VOL_ID})
        assert usb_volume_lock.fix_allowed(stick) is False
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "usb_volume_busy"
    assert chat_calls == []
    assert usb_volume_lock.fix_allowed(stick) is True


def test_fix_without_the_warning_confirmation_is_refused(
    client: TestClient, stick: Path, chat_calls: list[dict[str, Any]]
) -> None:
    """[if] the user has not confirmed the warning modal [then] fail if the fix runs, [else stop]."""
    check = _check_body(client)
    for confirmation in ("", "yes"):
        response = client.post(_FIX, json={"volume_id": _VOL_ID, "check": check, "confirmation": confirmation})
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "usb_fix_not_confirmed"


def test_confirmed_fix_is_refused_while_held_and_returns_unapplied_steps_when_idle(
    client: TestClient, stick: Path, chat_calls: list[dict[str, Any]]
) -> None:
    """[if] export holds the stick [then] fail if a confirmed fix runs; idle, it claims nothing was applied, [else stop]."""
    check = _check_body(client)
    body = {"volume_id": _VOL_ID, "check": check, "confirmation": agent_check.FIX_CONFIRMATION_PHRASE}
    with usb_volume_lock.volume_operation(stick):
        busy = client.post(_FIX, json=body)
    assert busy.status_code == 409
    assert busy.json()["detail"]["code"] == "usb_volume_busy"
    done = client.post(_FIX, json=body)
    assert done.status_code == 200, done.text
    assert done.json()["applied"] is False
    assert done.json()["steps"] == _REPLY["fix_suggestions"]


def test_check_without_an_xai_key_is_unavailable(
    client: TestClient, stick: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] no xAI key is configured [then] fail if the check answers 200 without a model, [else stop]."""
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    response = client.post(_CHECK, json={"volume_id": _VOL_ID})
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "usb_agent_unavailable"


def test_check_with_a_malformed_model_reply_is_a_bad_gateway(
    client: TestClient, stick: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the model reply is malformed [then] fail if it is served as a report, [else stop]."""
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    monkeypatch.setattr(agent_check, "_grok_with_web", lambda **_: ({"summary": "s"}, "grok-test"))
    response = client.post(_CHECK, json={"volume_id": _VOL_ID})
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "usb_agent_reply_invalid"
