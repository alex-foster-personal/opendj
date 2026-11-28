"""Closed-vendor discovery registry and stub coverage (COMPATINT-16070).

[if] vendor stubs are loaded [then] rekordbox and djay discovery reports three coverage axes, [else stop].
"""

from __future__ import annotations

import socket
import subprocess
import sys
from pathlib import Path

import pytest

from apps.compatint.discover_vendors import (
    discover_all_vendors,
    load_vendor_stubs,
    render_vendor_discovery_report,
)
from apps.compatint.schema import VendorChannel, VendorChannelDiscoveryResult
from apps.compatint.vendors import (
    VendorAdapterSpec,
    all_vendors,
    ensure_vendor_adapters_loaded,
    register_vendor,
    validate_vendor_adapter,
)

pytestmark = pytest.mark.requirement("COMPATINT-16070")

_FIXTURE = Path(__file__).parent / "fixtures" / "vendor_archive_stubs.json"
_REPO_ROOT = Path(__file__).resolve().parents[2]


def _report():
    stubs = load_vendor_stubs(_FIXTURE)
    return discover_all_vendors(stubs)


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("vendor discovery touched the network")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


def test_registry_lists_rekordbox_and_djay() -> None:
    """[if] vendor modules import [then] rekordbox and djay are registered, [else stop]."""
    ensure_vendor_adapters_loaded()
    names = {spec.name for spec in all_vendors()}
    assert names == {"djay", "rekordbox"}


def test_rekordbox_discovery_from_stubs() -> None:
    """[if] rekordbox stubs run [then] stable discovered releases are non-exhaustive, [else stop]."""
    report = _report()
    rb = next(d for d, _ in report.vendors if d.vendor == "rekordbox")
    desktop = next(ch for ch in rb.channels if ch.channel == "desktop")
    assert desktop.list_kind == "discovered"
    assert desktop.exhaustive is False
    assert len(desktop.stable_releases) == 2
    assert {r.identifier for r in desktop.stable_releases} == {"7.0.2", "7.0.1"}


def test_djay_discovery_from_stubs() -> None:
    """[if] djay stubs run [then] stable discovered releases are non-exhaustive, [else stop]."""
    report = _report()
    dj = next(d for d, _ in report.vendors if d.vendor == "djay")
    desktop = next(ch for ch in dj.channels if ch.channel == "desktop")
    assert desktop.list_kind == "discovered"
    assert desktop.exhaustive is False
    assert len(desktop.stable_releases) == 2
    assert {r.identifier for r in desktop.stable_releases} == {"5.2.0", "5.1.1"}


def test_desktop_and_mobile_reported_separately() -> None:
    """[if] rekordbox stubs run [then] desktop and mobile discovery fractions differ, [else stop]."""
    report = _report()
    text = render_vendor_discovery_report(report)
    assert "rekordbox desktop discovery coverage: 2/3" in text
    assert "rekordbox mobile discovery coverage: 1/2" in text
    rb = next(d for d, _ in report.vendors if d.vendor == "rekordbox")
    mobile = next(ch for ch in rb.channels if ch.channel == "mobile")
    assert mobile.stable_releases[0].platforms == ["mobile"]


def test_report_prints_three_coverage_fractions() -> None:
    """[if] vendor discovery finishes [then] discovery acquisition extraction fractions print, [else stop]."""
    text = render_vendor_discovery_report(_report())
    assert "discovery coverage:" in text
    assert "acquisition coverage:" in text
    assert "extraction coverage:" in text
    assert "/3" in text or "/2" in text


def test_registry_refuses_seed_only_adapter() -> None:
    """[if] a seed-only adapter registers [then] validation refuses it, [else stop]."""

    def _noop(channel: VendorChannel, html: str, source: str) -> VendorChannelDiscoveryResult:
        raise NotImplementedError

    spec = VendorAdapterSpec(
        name="seed-only-test",
        channels=("desktop",),
        discover_channel=_noop,
        discovers_from_capture=False,
    )
    with pytest.raises(ValueError, match="seed-only"):
        validate_vendor_adapter(spec)
    with pytest.raises(ValueError, match="seed-only"):
        register_vendor(spec)


def test_cli_discover_vendors_prints_report() -> None:
    """[if] discover-vendors CLI runs on stubs [then] stdout carries coverage text, [else stop]."""
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "apps.compatint",
            "discover-vendors",
            "--stubs",
            str(_FIXTURE),
        ],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "rekordbox desktop discovery coverage:" in done.stdout
    assert "acquisition coverage:" in done.stdout
