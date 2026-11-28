"""LIGHT-12 OS2L discovery (issue #9871).

[if] OS2L discovery misses an instance, returns a port-0 one, or does not name a missing tool [then] fail, [else stop].
[if] the dns-sd or avahi-browse output for two OS2L instances does not give two servers with
host and port, a port-0 instance is returned, or a missing tool is not named [then] fail,
[else stop].
[if] a discovery subprocess fails, times out, or mixes malformed records without logging them [then] fail, [else stop].
"""

from __future__ import annotations

import importlib.util
import logging
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from apps.lighting import os2l_discovery
from apps.lighting.os2l_discovery import (
    AVAHI_BROWSE,
    AVAHI_TIMEOUT_S,
    DNS_SD,
    Os2lDiscoveryUnavailable,
    Os2lServer,
    discover_os2l,
    parse_avahi_resolved,
    parse_dns_sd_browse,
    servers_from_dns_sd,
)

pytestmark = [pytest.mark.requirement("LIGHT-9961")]

FIXTURES = Path(__file__).parent / "fixtures"
EXPECTED = [Os2lServer("Light Rig", "lightpc.local", 4444), Os2lServer("Booth Desk 2", "booth-desk.local", 50123)]

_DNS_SD_PTY_SKIP = (
    "dns-sd discovery streams subprocess output through pty.openpty(), which is not available on this platform"
)
_DNS_SD_PTY_TESTS = pytest.mark.skipif(
    importlib.util.find_spec("pty") is None,
    reason=_DNS_SD_PTY_SKIP,
)


def _write_python_cli(path: Path, source: str) -> None:
    path.write_text(f"#!{sys.executable}\n{source}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _lines(name: str) -> list[str]:
    return (FIXTURES / name).read_text().splitlines()


def test_dns_sd_browse_and_lookup_output_gives_two_servers() -> None:
    """[if] the dns-sd -B and -L output lists two instances [then] two results with host and port."""
    lines = _lines("dns_sd_browse_os2l.txt")
    assert parse_dns_sd_browse(lines) == ["Light Rig", "Booth Desk 2"]
    assert servers_from_dns_sd(lines, lines) == EXPECTED


def test_avahi_output_gives_two_servers() -> None:
    """[if] avahi-browse -p -r lists two instances [then] two results with host and port."""
    assert parse_avahi_resolved(_lines("avahi_browse_os2l.txt")) == EXPECTED


def test_neither_tool_on_path_names_both(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] neither DNS-SD tool exists on PATH [then] Os2lDiscoveryUnavailable names both."""
    monkeypatch.setattr(os2l_discovery.shutil, "which", lambda _tool: None)
    with pytest.raises(Os2lDiscoveryUnavailable, match=r"dns-sd.*avahi-browse"):
        discover_os2l(browse_s=0.1)


def test_port_zero_instance_is_dropped_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    """[if] an instance resolves to no port [then] it is dropped and logged by name."""
    lines = [line.replace("lightpc.local.:4444", "lightpc.local.:0") for line in _lines("dns_sd_browse_os2l.txt")]
    with caplog.at_level(logging.WARNING, logger=os2l_discovery.__name__):
        servers = servers_from_dns_sd(lines, lines)
    assert servers == EXPECTED[1:]
    assert "'Light Rig'" in caplog.text and "no port" in caplog.text
    avahi = [line.replace(";4444;", ";0;") for line in _lines("avahi_browse_os2l.txt")]
    assert parse_avahi_resolved(avahi) == EXPECTED[1:]


def test_unresolved_instance_is_dropped_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    """[if] a browsed instance never resolves [then] it is dropped and logged by name."""
    lines = _lines("dns_sd_browse_os2l.txt")
    browse = [line for line in lines if "can be reached" not in line or "Booth" in line]
    with caplog.at_level(logging.WARNING, logger=os2l_discovery.__name__):
        assert servers_from_dns_sd(browse, browse) == EXPECTED[1:]
    assert "'Light Rig' did not resolve" in caplog.text


@pytest.mark.requirement("TESTINFRA-14161")
@_DNS_SD_PTY_TESTS
def test_dns_sd_exits_before_output_names_dns_sd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] dns-sd exits unsuccessfully [then] discovery raises unavailable naming dns-sd."""
    wrapper = tmp_path / "dns-sd"
    _write_python_cli(wrapper, "import sys\nsys.exit(9)\n")
    monkeypatch.setattr(os2l_discovery.shutil, "which", lambda tool: str(wrapper) if tool == DNS_SD else None)
    with pytest.raises(Os2lDiscoveryUnavailable, match=r"dns-sd exited 9"):
        discover_os2l(browse_s=0.2)


@pytest.mark.requirement("TESTINFRA-14161")
def test_avahi_exits_nonzero_names_avahi_browse(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] avahi-browse exits unsuccessfully [then] discovery raises unavailable naming avahi-browse."""

    def fake_which(tool: str) -> str | None:
        return "/usr/bin/avahi-browse" if tool == AVAHI_BROWSE else None

    def fake_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 1, "", "Failed to contact Avahi daemon")

    monkeypatch.setattr(os2l_discovery.shutil, "which", fake_which)
    monkeypatch.setattr(os2l_discovery.subprocess, "run", fake_run)
    with pytest.raises(Os2lDiscoveryUnavailable, match=r"avahi-browse exited 1"):
        discover_os2l(browse_s=0.1)


@pytest.mark.requirement("TESTINFRA-14161")
def test_avahi_exceeds_budget_reports_bounded_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] avahi-browse exceeds its browse window [then] discovery reports a bounded timeout failure."""

    def fake_which(tool: str) -> str | None:
        return "/usr/bin/avahi-browse" if tool == AVAHI_BROWSE else None

    def fake_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=argv, timeout=float(kwargs["timeout"]))

    monkeypatch.setattr(os2l_discovery.shutil, "which", fake_which)
    monkeypatch.setattr(os2l_discovery.subprocess, "run", fake_run)
    with pytest.raises(Os2lDiscoveryUnavailable, match=rf"avahi-browse did not finish within {AVAHI_TIMEOUT_S:.0f}s"):
        discover_os2l()


@pytest.mark.requirement("TESTINFRA-14161")
@_DNS_SD_PTY_TESTS
def test_dns_sd_hung_browse_terminates_within_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] dns-sd browse exceeds its window [then] discovery terminates within the bounded window."""
    wrapper = tmp_path / "dns-sd"
    _write_python_cli(wrapper, "import time\ntime.sleep(30)\n")
    monkeypatch.setattr(os2l_discovery.shutil, "which", lambda tool: str(wrapper) if tool == DNS_SD else None)
    browse_s = 0.15
    began = time.monotonic()
    servers = discover_os2l(browse_s=browse_s)
    elapsed = time.monotonic() - began
    assert servers == []
    assert elapsed < browse_s + os2l_discovery.TERM_GRACE_S + 1.0, "hung dns-sd must be cut off by the browse window"


@pytest.mark.requirement("TESTINFRA-14161")
def test_mixed_valid_and_malformed_avahi_records_logged(caplog: pytest.LogCaptureFixture) -> None:
    """[if] avahi output mixes valid and malformed records [then] valid stay and malformed are logged."""
    lines = list(_lines("avahi_browse_os2l.txt"))
    lines.append("=;eth0;IPv4;Broken\032Rig;_os2l._tcp;local;broken.local;10.0.0.9;0;")
    lines.append("not a service record")
    with caplog.at_level(logging.WARNING, logger=os2l_discovery.__name__):
        servers = parse_avahi_resolved(lines)
    assert servers == EXPECTED
    assert "resolved to no port" in caplog.text and "Broken" in caplog.text


@pytest.mark.requirement("TESTINFRA-14161")
def test_mixed_valid_and_malformed_dns_sd_records_logged(caplog: pytest.LogCaptureFixture) -> None:
    """[if] dns-sd output mixes valid and malformed records [then] valid stay and malformed are logged."""
    lines = list(_lines("dns_sd_browse_os2l.txt"))
    lines.append("Timestamp     A/R Flags  if  ggg  _other._tcp. local. junk")
    lines = [ln.replace("booth-desk.local.:50123", "booth-desk.local.:0") for ln in lines]
    with caplog.at_level(logging.WARNING, logger=os2l_discovery.__name__):
        servers = servers_from_dns_sd(lines, lines)
    assert servers == EXPECTED[:1]
    assert "'Booth Desk 2' resolved to no port" in caplog.text


@pytest.mark.skipif(os2l_discovery.available_tool() is None, reason="no dns-sd or avahi-browse on this host")
def test_live_browse_returns_a_list_without_port_zero() -> None:
    """[if] a DNS-SD tool exists [then] a live browse returns servers, none with port 0."""
    try:
        servers = discover_os2l(browse_s=0.5)
    except Os2lDiscoveryUnavailable as error:  # avahi-browse present but no daemon reachable
        pytest.skip(f"DNS-SD client present but unusable here: {error}")
    assert all(server.port > 0 for server in servers)
