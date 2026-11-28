"""B2BREADDR-05 over HTTP: the pairing status, the PEER proxy and the CLI say searching, then readdressed.

A real engine app (the pairing, nearby and peer routers) with a real ``PeerWatch`` from
``watch_for``, ticked by hand, against a real second laptop: its own ``PairingService``,
``NearbyService`` and LAN door on a loopback socket. The partner "moves" by closing its door and
opening it on another port (an address here is ``host:port``). Only Bonjour is replaced, by the
partner's own advert; every proof crosses real sockets through the real door.

- [if] the status of a pairing whose partner is gone still reads connected, or omits the address [then] fail
- [if] the PEER proxy's refusal does not say the partner is being searched for [then] fail
- [if] after the partner is found the peer config still names the old address [then] fail
- [if] ``opendj b2b_pair status`` prints Link status keys instead of the pairing [then] fail
- [if] a paired partner moves [then] route, proxy, peer config and CLI all name the old and the new address, [else stop]
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.b2b_pairing import b2b_mdns, b2b_readdress
from apps.b2b_pairing import b2b_nearby as bn
from apps.b2b_pairing.b2b_pairing import PairingRecord
from apps.b2b_pairing.b2b_service import PairingService
from apps.opendj_cli import link_cli
from apps.webui.server.routes import b2b_nearby as nearby_routes
from apps.webui.server.routes import b2b_pairing as pairing_routes
from apps.webui.server.routes import b2b_peer

pytestmark = [pytest.mark.requirement("B2BREADDR-05"), pytest.mark.requirement("B2BREADDR-06")]

TOKEN = "route-test-pairing-token-0123456789abcdef"
LOOPBACK_PORTS = {"lo": "Ethernet", "lo0": "Ethernet"}


class _Flags:
    def enabled(self, flag_id: str) -> bool:
        return flag_id == "link.tempo_sync"


class _Partner:
    """The other laptop: real services, a real door, and whatever it advertises."""

    def __init__(self, root: Path) -> None:
        self.pairing = PairingService(
            root, engine_port=lambda: 1, label="Air", set_peer=lambda _c: None, hardware_ports=lambda: LOOPBACK_PORTS
        )
        self.nearby = bn.NearbyService(self.pairing, root, lambda: LOOPBACK_PORTS)

    def open(self) -> int:
        self.nearby.start()
        return int(self.pairing.open_door())

    def move(self) -> int:
        """Close the door and open it elsewhere: the old ``host:port`` is dead, the token is kept."""
        record = self.pairing.record
        assert record is not None
        self.pairing.shutdown()
        self.pairing.record = None  # so the door reopens on a new OS-picked port, not the saved one
        port = int(self.pairing.open_door())
        self.pairing.adopt(replace(record, door_port=port))
        return port


@pytest.fixture
def rig(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[FastAPI, _Partner, dict[int, dict[str, str]]]]:
    adverts: dict[int, dict[str, str]] = {}

    class _Advert:
        def __init__(self, instance: str, port: int, txt: dict[str, str], stype: str | None = None) -> None:
            self.port = port
            adverts[port] = dict(txt)

        def alive(self) -> bool:
            return self.port in adverts

        def stop(self) -> None:
            adverts.pop(self.port, None)

    def scan(*_args: Any, **_kwargs: Any) -> b2b_mdns.ScanResult:
        return b2b_mdns.ScanResult(
            [
                b2b_mdns.Resolved(f"Open DJ {port}", "there.local", port, dict(txt), [("127.0.0.1", "lo")])
                for port, txt in adverts.items()
            ]
        )

    monkeypatch.setattr(b2b_mdns, "available", lambda: True)
    monkeypatch.setattr(b2b_mdns, "Advertiser", _Advert)
    monkeypatch.setattr(b2b_mdns, "scan", scan)
    monkeypatch.setattr(nearby_routes, "_hardware_ports", lambda: LOOPBACK_PORTS)
    monkeypatch.setattr(b2b_readdress, "TICK_S", 3600.0)  # the watch thread sleeps; the test ticks
    monkeypatch.setenv(b2b_peer.MACHINE_LABEL_ENV, "Silver")
    app = FastAPI()
    for routes in (b2b_peer, pairing_routes, nearby_routes):
        app.include_router(routes.router, prefix="/api/v1")
    app.state.feature_flags = _Flags()
    app.state.state_db_path = str(tmp_path / "silver" / "state.db")
    app.state.port = 1
    partner = _Partner(tmp_path / "air")
    yield app, partner, adverts
    nearby_routes.shutdown(app)
    pairing_routes.shutdown(app)
    partner.nearby.stop()
    partner.pairing.shutdown()


def test_status_proxy_peer_config_and_cli_follow_the_partner_to_its_new_address(
    rig: tuple[FastAPI, _Partner, dict[int, dict[str, str]]], capsys: pytest.CaptureFixture[str]
) -> None:
    app, partner, _adverts = rig
    client = TestClient(app)
    silver = pairing_routes.service_for(app)
    old_port = partner.open()
    silver_port = silver.open_door()
    partner.pairing.adopt(
        PairingRecord(
            peer_device_id=silver.device_id,
            peer_label="Silver",
            peer_host="127.0.0.1",
            peer_door_port=silver_port,
            token=TOKEN,
            door_port=old_port,
            paired_at="t",
            role="joiner",
        )
    )
    silver.adopt(
        PairingRecord(
            peer_device_id=partner.pairing.device_id,
            peer_label="Air",
            peer_host="127.0.0.1",
            peer_door_port=old_port,
            token=TOKEN,
            door_port=silver_port,
            paired_at="t",
            role="inviter",
        )
    )
    watch = nearby_routes.watch_for(app)
    assert pairing_routes.service_for(app).watch is watch and nearby_routes.watch_for(app) is watch, (
        "one watch per engine"
    )
    watch.tick()
    connected = client.get("/api/v1/b2b/pairing").json()
    assert (connected["peer_state"], connected["peer_address"]) == ("connected", f"127.0.0.1:{old_port}"), connected
    assert (
        connected["peer_previous_address"] is None
        and connected["peer_search_s"] is None
        and connected["peer_refused"] == 0
    )

    adverts_before = dict(_adverts)
    new_port = partner.move()
    assert new_port != old_port
    _adverts.clear()  # Bonjour has not caught up with the move yet
    for _ in range(b2b_readdress.FAILS_BEFORE_SEARCH):
        watch.tick()
    searching = client.get("/api/v1/b2b/pairing")
    assert searching.status_code == 200, searching.text
    body = searching.json()
    assert body["peer_state"] == "searching", "if a dead partner still reads connected then nobody is told"
    assert body["peer_address"] == f"127.0.0.1:{old_port}" and body["peer_search_attempts"] == 1
    assert isinstance(body["peer_search_s"], float) and "Looking for Air" in body["peer_state_detail"]
    refused = client.get("/api/v1/b2b/peer/now-playing")
    assert refused.status_code == 502
    detail = refused.json()["detail"]
    assert detail["code"] == "peer_unreachable" and detail["peer_state"] == "searching", detail
    assert detail["peer_address"] == f"127.0.0.1:{old_port}"
    link_cli._print_payload(link_cli.PAIRING_PATH, body)
    printed = capsys.readouterr().out
    assert "peer_state: searching" in printed and f"last address 127.0.0.1:{old_port}" in printed, printed
    assert "carabiner" not in printed, "if b2b_pair status prints Link status keys then the pairing is not shown at all"

    assert adverts_before, "control: the partner was advertised before it moved"
    partner.nearby.pairing_changed()  # Bonjour catches up: the partner is listed at its new door
    watch._last_search = float("-inf")  # the retry gap, not waited out in a test
    watch.tick()
    found = client.get("/api/v1/b2b/pairing").json()
    assert found["peer_state"] == "readdressed", found
    assert (found["peer_previous_address"], found["peer_address"]) == (f"127.0.0.1:{old_port}", f"127.0.0.1:{new_port}")
    assert found["peer_url"] == f"http://127.0.0.1:{new_port}" and found["peer_search_s"] is None
    assert isinstance(found["peer_recovery_s"], float)
    assert client.get("/api/v1/b2b/peer").json()["url"] == f"http://127.0.0.1:{new_port}", (
        "if the peer config keeps the old url then decks, shouts and partner audio poll a dead address"
    )
    assert partner.pairing.record is not None and partner.pairing.record.peer_door_port == silver_port
    link_cli._print_payload(link_cli.PAIRING_PATH, found)
    printed = capsys.readouterr().out
    assert f"peer_state: readdressed 127.0.0.1:{old_port} -> 127.0.0.1:{new_port}" in printed, printed


def test_a_laptop_with_no_pairing_reads_all_null(rig: tuple[FastAPI, _Partner, dict[int, dict[str, str]]]) -> None:
    app, _partner, _adverts = rig
    client = TestClient(app)
    body = client.get("/api/v1/b2b/pairing").json()
    assert body["paired"] is False
    assert {key: body[key] for key in b2b_readdress.idle_status()} == b2b_readdress.idle_status()
    no_peer = client.get("/api/v1/b2b/peer/now-playing")
    assert no_peer.status_code == 409 and no_peer.json()["detail"]["peer_state"] is None
