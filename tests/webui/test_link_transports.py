"""LINK-32: GET /api/v1/link/transports, the B2B panel's list of possible Link paths.

Real commands throughout on macOS (networksetup, route, psutil, a real TCP connect);
the parser tests run on captured text from a real Mac (silver, Sat 10 Oct 2026).

[if] networksetup names bridge0 "Thunderbolt Bridge" and en0 "Wi-Fi" [then] they classify bridge and wifi, [else stop].
[if] a device is a Thunderbolt N member port, loopback or AWDL [then] it is not listed as a Link path, [else stop].
[if] the device is utun (Tailscale) [then] it classifies vpn, never a LAN path, [else stop].
[if] no peer URL is set or it is a loopback tunnel [then] every row is in_use unknown, never a guess, [else stop].
[if] the peer URL host routes out of a LAN interface [then] exactly that row is in_use yes, [else stop].
[if] the internet row is answered [then] it is available false with the multicast reason, [else stop].
[if] link.tempo_sync is off [then] the route answers 403, [else stop].
"""

from __future__ import annotations

import subprocess
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.ableton_link.link_transports import (
    TRANSPORT_ORDER,
    classify_interface,
    parse_hardware_ports,
    parse_route_interface,
)
from apps.webui.server.routes import b2b_peer
from apps.webui.server.routes import link_tempo as link_routes

pytestmark = [pytest.mark.requirement("LINK-32")]

darwin_only = pytest.mark.skipif(sys.platform != "darwin", reason="networksetup and route are macOS tools")

HARDWARE_PORTS_TEXT = """
Hardware Port: Ethernet Adapter (en4)
Device: en4
Ethernet Address: 06:92:37:ab:58:cd

Hardware Port: Thunderbolt Bridge
Device: bridge0
Ethernet Address: 36:02:43:fd:69:c0

Hardware Port: Wi-Fi
Device: en0
Ethernet Address: 6c:7e:67:d1:8a:e2

Hardware Port: Thunderbolt 1
Device: en1
Ethernet Address: 36:02:43:fd:69:c0

Hardware Port: USB 10/100/1000 LAN
Device: en7
Ethernet Address: 00:e0:4c:00:00:01

VLAN Configurations
===================
"""


class _Flags:
    def __init__(self, on: bool) -> None:
        self.on = on

    def enabled(self, flag_id: str) -> bool:
        assert flag_id == "link.tempo_sync"
        return self.on


def _client(flag_on: bool = True) -> TestClient:
    app = FastAPI()
    app.include_router(link_routes.router, prefix="/api/v1")
    app.include_router(b2b_peer.router, prefix="/api/v1")
    app.state.feature_flags = _Flags(flag_on)
    return TestClient(app)


def test_hardware_ports_parse_and_classify() -> None:
    ports = parse_hardware_ports(HARDWARE_PORTS_TEXT)
    assert ports == {
        "en4": "Ethernet Adapter (en4)",
        "bridge0": "Thunderbolt Bridge",
        "en0": "Wi-Fi",
        "en1": "Thunderbolt 1",
        "en7": "USB 10/100/1000 LAN",
    }
    assert classify_interface("bridge0", ports["bridge0"]) == "bridge"
    assert classify_interface("en0", ports["en0"]) == "wifi"
    assert classify_interface("en7", ports["en7"]) == "wired"
    assert classify_interface("en4", ports["en4"]) == "wired"
    # Not paths of their own: bridge member port, loopback, AWDL (no hardware port).
    assert classify_interface("en1", ports["en1"]) is None
    assert classify_interface("lo0", None) is None
    assert classify_interface("awdl0", None) is None
    assert classify_interface("utun4", None) == "vpn"
    assert parse_route_interface("   route to: 192.168.0.1\n  interface: en0\n") == "en0"
    assert parse_route_interface("route: writing to routing socket: not in table\n") is None


def test_flag_off_is_403() -> None:
    response = _client(flag_on=False).get("/api/v1/link/transports")
    assert response.status_code == 403
    assert "link.tempo_sync" in response.json()["detail"]


@darwin_only
def test_no_peer_and_loopback_peer_answer_unknown_never_a_guess() -> None:
    client = _client()
    body = client.get("/api/v1/link/transports").json()
    assert [t["id"] for t in body["transports"]] == list(TRANSPORT_ORDER)
    assert {t["in_use"] for t in body["transports"]} == {"unknown"}
    assert "No peer URL" in body["peer"]["reason"]
    internet = body["transports"][-1]
    assert internet["available"] is False and "multicast" in internet["note"] and "Tailscale" in internet["note"]
    # The PEER row's PUT is what this route reads (same state key as b2b_peer.py).
    assert client.put("/api/v1/b2b/peer", json={"url": "http://127.0.0.1:17711"}).status_code == 200
    body = client.get("/api/v1/link/transports").json()
    assert {t["in_use"] for t in body["transports"]} == {"unknown"}
    assert "loopback tunnel" in body["peer"]["reason"]
    assert all(t["rtt_ms"] is None for t in body["transports"])


def _default_gateway() -> str | None:
    out = subprocess.run(["route", "-n", "get", "default"], capture_output=True, text=True, check=False).stdout
    for line in out.splitlines():
        if line.strip().startswith("gateway:"):
            return line.split(":", 1)[1].strip()
    return None


@darwin_only
def test_lan_peer_marks_exactly_its_route_interface_in_use() -> None:
    gateway = _default_gateway()
    if gateway is None:
        pytest.skip("no default route on this host")
    # Control derived independently of the module: what route itself says, and what networksetup calls it.
    device = parse_route_interface(
        subprocess.run(["route", "-n", "get", gateway], capture_output=True, text=True, check=True).stdout
    )
    ports = parse_hardware_ports(
        subprocess.run(["networksetup", "-listallhardwareports"], capture_output=True, text=True, check=True).stdout
    )
    assert device is not None
    expected = classify_interface(device, ports.get(device))
    if expected not in ("bridge", "wired", "wifi"):
        pytest.skip(f"default route leaves on {device} ({expected}), not a LAN path")
    client = _client()
    assert client.put("/api/v1/b2b/peer", json={"url": f"http://{gateway}:80"}).status_code == 200
    body = client.get("/api/v1/link/transports").json()
    in_use = {t["id"]: t["in_use"] for t in body["transports"]}
    assert [k for k, v in in_use.items() if v == "yes"] == [expected], in_use
    assert body["peer"]["device"] == device
    row = next(t for t in body["transports"] if t["id"] == expected)
    assert row["available"] is True and any(i["device"] == device for i in row["interfaces"])
    assert device in row["note"]


@pytest.mark.parametrize(
    "failure",
    [
        subprocess.TimeoutExpired(["route"], 2.0),
        FileNotFoundError(2, "No such file or directory", "route"),
        OSError(13, "Permission denied"),
        RuntimeError("route -n get 192.0.2.10 exited 1: not in table"),
    ],
    ids=["timeout", "missing-binary", "oserror", "nonzero-exit"],
)
def test_route_failure_answers_unknown_not_500(monkeypatch: pytest.MonkeyPatch, failure: BaseException) -> None:
    """[if] the route command times out, is missing or errors [then] 200 with every row unknown and the reason, [else stop]."""
    from apps.ableton_link import link_transports

    def _raise(argv: list[str]) -> str:
        assert argv[:3] == ["route", "-n", "get"], argv  # only the route probe is failed
        raise failure

    monkeypatch.setattr(link_transports, "_run", _raise)
    monkeypatch.setitem(link_routes._CACHE, "ports", (float("inf"), parse_hardware_ports(HARDWARE_PORTS_TEXT)))
    link_routes._CACHE.pop("transports", None)
    client = _client()
    # TEST-NET-1 literal: no DNS, never loopback, so the route probe is the step that runs.
    assert client.put("/api/v1/b2b/peer", json={"url": "http://192.0.2.10:80"}).status_code == 200
    response = client.get("/api/v1/link/transports")
    assert response.status_code == 200, response.text
    body = response.json()
    assert {t["in_use"] for t in body["transports"]} == {"unknown"}
    assert body["peer"]["device"] is None and body["peer"]["kind"] is None
    assert type(failure).__name__ in body["peer"]["reason"] and "unknown" in body["peer"]["reason"]
    link_routes._CACHE.pop("transports", None)
    link_routes._CACHE.pop("ports", None)
