"""Shared fixtures and helpers for USB volume tests.

Used by sibling ``test_usb_volumes_*.py`` modules. Register with
``pytest_plugins`` in ``test_usb_volumes.py`` (issue #11018, parent #1390).
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.feature_flags import FlagRefusal, load_flags
from apps.shared.sandbox import STORE_BUILD_REFUSAL_CODE, STORE_BUILD_REFUSAL_TITLE
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend
from apps.webui.server.routes import usb_volumes as usb_mod
from apps.webui.server.routes.usb_gate import UsbExportGate
from apps.webui.server.routes.usb_volumes import UsbDiscovery, UsbDiscoveryUnavailable

_ENABLED_GATE = UsbExportGate(flag_enabled=True, refusal=None)
_DISABLED_LOCALLY_GATE = UsbExportGate(flag_enabled=False, refusal=None)
_DISABLED_BY_STORE_PROFILE_GATE = UsbExportGate(
    flag_enabled=False,
    refusal=FlagRefusal(
        code=STORE_BUILD_REFUSAL_CODE,
        message="usb.export is off in this build.",
        ui_title=STORE_BUILD_REFUSAL_TITLE,
    ),
)


@pytest.fixture(autouse=True)
def _reset_usb_state() -> None:
    usb_mod._reset_state_for_tests()


def _make_app(*, simulation: bool, monkeypatch: pytest.MonkeyPatch):
    if simulation:
        monkeypatch.setenv("MDT_USB_SIMULATION", "1")
    else:
        monkeypatch.delenv("MDT_USB_SIMULATION", raising=False)
    return create_app(
        backend=InMemoryBackend(),
        bind_host="127.0.0.1",
        hostname="test-host",
        mount_frontend=False,
    )


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.delenv("MDT_BUILD_PROFILE", raising=False)
    monkeypatch.delenv("MDT_FEATURE_FLAGS_FILE", raising=False)
    data_dir = tmp_path / "data"
    (data_dir / "state").mkdir(parents=True)
    app = _make_app(simulation=True, monkeypatch=monkeypatch)
    app.state.data_dir = data_dir
    app.state.feature_flags = load_flags(data_dir)
    with TestClient(app) as c:
        yield c


def _empty_root(tmp_path: Path) -> UsbDiscovery:
    """A real, empty volumes root: the scan lists it for real and probes no stick,
    so the scan loop runs end to end on any host without diskutil. Sticks
    themselves are not driven here (see private-path-redacted)."""
    root = tmp_path / "Volumes"
    root.mkdir()
    return UsbDiscovery(volumes_root=root, diskutil_command="/nonexistent/diskutil")


def _scan_in_thread(discovery: UsbDiscovery) -> tuple[threading.Thread, list[object]]:
    out: list[object] = []

    def run() -> None:
        try:
            out.append(usb_mod._scan_volumes(discovery=discovery, force=True))
        except UsbDiscoveryUnavailable as exc:  # surfaced by the assertions below
            out.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, out


def _listed_stick() -> usb_mod.UsbVolume:
    return usb_mod.UsbVolume(
        id="vol:00000000-0000-0000-0000-0000000000AA",
        name="GIG-A",
        mount_path="/Volumes/GIG-A",
        kind="rekordbox",
        role="usb_stick",
    )
