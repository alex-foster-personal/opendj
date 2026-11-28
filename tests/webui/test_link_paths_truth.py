"""LINK-50..LINK-52: the B2B panel's paths say what each answer MEANS, from evidence.

Fixtures are real captures from silver, Sat 10 Oct 2026, in tests/webui/fixtures/link_paths/:
``networksetup -listallhardwareports``, ``ifconfig``, ``route -n get`` for a Wi-Fi peer,
the cable peer, the cable's 169.254 sibling peer and an internet host, and 20 Wi-Fi round
trips. The listener test uses real sockets on a private multicast group, never Link's own.

[if] en4 "Ethernet Adapter (en4)" carries only a 169.254 address [then] it is the cable, not "Wired LAN", [else stop].
[if] the cable-sibling rule is deleted or loosened [then] these tests go red (mutation, both directions), [else stop].
[if] the route to the peer names a gateway [then] the peer channel is "internet", never the Wi-Fi row, [else stop].
[if] the peer channel is over Tailscale and Link hears no peer [then] a warn says "Link sync needs the same local network", [else stop].
[if] the peer channel is on the cable while Link peers are heard only on Wi-Fi [then] the rows say so separately, [else stop].
[if] Carabiner counts more peers than were heard [then] rows with none heard say unknown, never "no", [else stop].
[if] Carabiner is joined with 0 peers while Link peers are heard [then] the Local Network block warning shows, [else stop].
[if] 20 round trips are in the window [then] p50, p90 and the count are reported, never one sample, [else stop].
[if] a datagram on the group is not Link's header [then] it is not counted as a peer, [else stop].
"""

from __future__ import annotations

import json
import random
import socket
import sys
import time
import types
from collections.abc import Callable
from pathlib import Path

import pytest

from apps.ableton_link import link_transports as lt
from apps.webui.server.routes import link_tempo as link_routes  # the platform's real hardware-port source
from apps.ableton_link.link_reach import (
    LinkReachListener,
    LinkReachSnapshot,
    interface_for_source,
    parse_link_message,
)

pytestmark = [pytest.mark.requirement("LINK-50")]

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "link_paths"
#: First 20 bytes of a Link "alive" datagram heard from a Wi-Fi peer on silver, Sat 10 Oct 2026.
LINK_ALIVE_HEAD = bytes.fromhex("5f617364705f760101050000427a602e702d7c6a")


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


PORTS = lt.parse_hardware_ports(_fixture("silver-networksetup-listallhardwareports.txt"))
IFCONFIG = lt.parse_ifconfig_ipv4(_fixture("silver-ifconfig-en0-en4-bridge0.txt"))


def _ips(device: str) -> list[str]:
    return [ip for ip, _ in IFCONFIG[device]]


# ---------------------------------------------------------------- cable vs wired (bug 3)


def test_fixture_parses_as_captured() -> None:
    assert (
        PORTS["en4"] == "Ethernet Adapter (en4)"
        and PORTS["bridge0"] == "Thunderbolt Bridge"
        and PORTS["en0"] == "Wi-Fi"
    )
    assert IFCONFIG["en4"] == [("169.254.205.33", "255.255.0.0")]
    assert IFCONFIG["bridge0"] == [("10.250.77.1", "255.255.255.252")]
    assert IFCONFIG["en0"] == [("192.168.0.52", "255.255.255.0")]
    # The cable's two links each have a partner on the far Mac (ARP), on different subnets.
    arp = _fixture("silver-arp-en4-bridge0.txt")
    assert "169.254.66.112" in arp and "on en4" in arp and "10.250.77.2" in arp and "on bridge0" in arp


def test_cable_sibling_is_the_cable_not_wired_lan() -> None:
    assert lt.classify_interface("en4", PORTS["en4"], _ips("en4")) == "bridge"
    assert lt.classify_interface("bridge0", PORTS["bridge0"], _ips("bridge0")) == "bridge"
    assert lt.classify_interface("en0", PORTS["en0"], _ips("en0")) == "wifi"
    # Controls the rule must NOT swallow: a DHCP lease on the same port name, and a named dongle.
    assert lt.classify_interface("en4", PORTS["en4"], ["192.168.0.77"]) == "wired"
    assert lt.classify_interface("en7", "USB 10/100/1000 LAN", ["169.254.9.9"]) == "wired"
    assert lt.classify_interface("en1", PORTS["en1"], []) is None  # bridge member port


def _mutated_classifier(old: str, new: str) -> Callable[..., object]:
    source = Path(lt.__file__).read_text(encoding="utf-8")
    assert source.count(old) == 1, f"mutation anchor not found exactly once: {old!r}"
    mutant = types.ModuleType("mutant_link_transports")
    sys.modules[mutant.__name__] = mutant  # dataclasses resolve annotations through sys.modules
    try:
        exec(compile(source.replace(old, new), "mutant", "exec"), mutant.__dict__)
    finally:
        del sys.modules[mutant.__name__]
    return mutant.classify_interface


def test_mutation_deleting_the_cable_rule_goes_red() -> None:
    mutant = _mutated_classifier("if CABLE_SIBLING_PORT.fullmatch(port) and _all_link_local(ipv4):", "if False:")
    assert mutant("en4", PORTS["en4"], _ips("en4")) == "wired"  # the bug comes back, so the test above bites


def test_mutation_loosening_the_cable_rule_goes_red() -> None:
    mutant = _mutated_classifier(
        "if CABLE_SIBLING_PORT.fullmatch(port) and _all_link_local(ipv4):", "if CABLE_SIBLING_PORT.fullmatch(port):"
    )
    assert mutant("en4", PORTS["en4"], ["192.168.0.77"]) == "bridge"  # overshoot: the DHCP control above catches it


# ---------------------------------------------------------------- routes


def test_route_fixtures_name_interface_and_gateway() -> None:
    assert lt.parse_route_interface(_fixture("silver-route-get-192.168.0.222.txt")) == "en0"
    assert lt.parse_route_interface(_fixture("silver-route-get-10.250.77.2.txt")) == "bridge0"
    assert lt.parse_route_interface(_fixture("silver-route-get-169.254.66.112.txt")) == "en4"
    assert not lt.route_has_gateway(_fixture("silver-route-get-192.168.0.222.txt"))
    assert not lt.route_has_gateway(_fixture("silver-route-get-10.250.77.2.txt"))
    assert lt.route_has_gateway(_fixture("silver-route-get-1.1.1.1.txt"))
    assert lt.parse_route_interface(_fixture("silver-route-get-1.1.1.1.txt")) == "en0"


# ---------------------------------------------------------------- RTT window (bug 4)


@pytest.mark.requirement("LINK-52")
def test_rtt_window_reports_p50_p90_and_count() -> None:
    samples = json.loads(_fixture("silver-wifi-http-rtt-ms-20-samples.json"))
    window = lt.RttWindow(size=20)
    window.add("peer", None, "timeout")
    for value in samples:
        window.add("peer", value, None)
    stats = window.stats("peer")
    assert (stats.p50_ms, stats.p90_ms, stats.samples, stats.failures) == (109.74, 293.76, 20, 1)
    assert stats.last_error is None
    window.add("peer", 1.7, None)  # 21st sample pushes out the oldest (424.887)
    assert window.stats("peer").samples == 20
    assert lt.RttWindow().stats("nobody").samples == 0


# ---------------------------------------------------------------- Link reach and warnings (bugs 1, 2, 5)


SUBNETS = {"en0": IFCONFIG["en0"], "en4": IFCONFIG["en4"], "bridge0": IFCONFIG["bridge0"]}


def _reach(by_device: dict[str, list[str]], listening_for_s: float = 30.0) -> LinkReachSnapshot:
    return LinkReachSnapshot(True, "test listener", ["192.168.0.52"], by_device, [], [], listening_for_s)


def _route(kind: str | None, device: str | None, error: str | None = None) -> lt.PeerRoute:
    return lt.PeerRoute("http://peer:1", "peer", "10.0.0.2", device, kind, None, "fixture route", None, error)


def test_source_address_maps_to_its_interface() -> None:
    assert interface_for_source("192.168.0.222", SUBNETS) == "en0"
    assert interface_for_source("169.254.66.112", SUBNETS) == "en4"
    assert interface_for_source("10.250.77.2", SUBNETS) == "bridge0"
    assert interface_for_source("8.8.8.8", SUBNETS) is None


def test_tailscale_peer_channel_with_no_link_peers_warns() -> None:
    out = lt.link_reach(_reach({}), lt.CarabinerView(connected=True, peers=0))
    warnings = lt.transport_warnings(_route("vpn", "utun4"), out)
    codes = {w.code: w for w in warnings}
    assert codes["peer_channel_remote"].severity == "warn"
    assert codes["peer_channel_remote"].text == "Peer info over the internet; Link sync needs the same local network."
    assert "Tailscale" in codes["peer_channel_remote"].title


def test_tailscale_peer_channel_with_lan_link_peers_is_info_not_warn() -> None:
    out = lt.link_reach(_reach({"en0": ["a"]}), lt.CarabinerView(connected=True, peers=1))
    (warning,) = lt.transport_warnings(_route("vpn", "utun4"), out)
    assert warning.code == "peer_channel_remote" and warning.severity == "info"


def test_cable_peer_channel_but_link_heard_only_on_wifi_is_reported_separately() -> None:
    reach = _reach({"en0": ["node-a", "node-b"]})
    out = lt.link_reach(reach, lt.CarabinerView(connected=True, peers=2))
    assert out.state == "heard" and out.devices_heard == ["en0"]
    assert lt._row_link(["bridge0", "en4"], reach, out)[:2] == ("no", 0)
    assert lt._row_link(["en0"], reach, out)[:2] == ("yes", 2)


def test_unheard_peers_make_quiet_rows_unknown_never_no() -> None:
    reach = _reach({"en0": ["node-a"]})
    out = lt.link_reach(reach, lt.CarabinerView(connected=True, peers=3))
    state, nodes, note = lt._row_link(["bridge0"], reach, out)
    assert (state, nodes) == ("unknown", 0) and "Carabiner counts 3" in note
    assert lt._row_link(["en0"], reach, out)[0] == "yes"


def test_listener_down_or_warming_up_is_unknown() -> None:
    down = lt.link_reach(
        LinkReachSnapshot(False, "could not listen on UDP 20808 ([Errno 48] Address already in use)"),
        lt.CarabinerView(True, 2),
    )
    assert down.state == "unknown" and "Address already in use" in down.reason and down.heard_nodes is None
    warming = lt.link_reach(_reach({}, listening_for_s=1.0), lt.CarabinerView(True, 2))
    assert warming.state == "unknown"


@pytest.mark.requirement("LINK-51")
def test_joined_with_zero_peers_while_peers_are_heard_is_a_local_network_block() -> None:
    out = lt.link_reach(_reach({"en0": ["node-a", "node-b"]}), lt.CarabinerView(connected=True, peers=0))
    (warning,) = lt.transport_warnings(_route("wifi", "en0"), out)
    assert warning.code == "local_network_blocked"
    assert (
        warning.text
        == "macOS is blocking Open DJ from the local network: System Settings > Privacy & Security > Local Network"
    )
    assert "TN3179" in warning.title


@pytest.mark.requirement("LINK-51")
def test_ehostunreach_on_a_lan_route_is_a_local_network_block() -> None:
    out = lt.link_reach(_reach({}), lt.CarabinerView(connected=None, peers=None))
    (warning,) = lt.transport_warnings(_route("wifi", "en0", error="EHOSTUNREACH"), out)
    assert warning.code == "local_network_blocked" and "EHOSTUNREACH" in warning.title


@pytest.mark.requirement("LINK-51")
def test_alone_names_local_network_as_a_likely_cause_and_link_off_says_nothing() -> None:
    out = lt.link_reach(_reach({}), lt.CarabinerView(connected=True, peers=0))
    (warning,) = lt.transport_warnings(_route("wifi", "en0"), out)
    assert warning.code == "link_alone" and "Local Network" in warning.text
    off = lt.link_reach(_reach({}), lt.CarabinerView(connected=None, peers=None))
    assert lt.transport_warnings(_route("wifi", "en0"), off) == []


# ---------------------------------------------------------------- the listener, real sockets


def test_link_header_parse() -> None:
    message = parse_link_message(LINK_ALIVE_HEAD + b"\x00" * 87)
    assert message is not None and (message.kind, message.ttl, message.node_id) == (1, 5, "427a602e702d7c6a")
    assert parse_link_message(b"M-SEARCH * HTTP/1.1\r\n" + b"\x00" * 20) is None
    assert parse_link_message(LINK_ALIVE_HEAD[:12]) is None


def test_listener_hears_a_link_datagram_and_ignores_others_on_a_private_group() -> None:
    group, port = "239.255.41.41", random.randint(40000, 49999)
    listener = LinkReachListener(group=group, port=port)
    listener.start()
    listener.join(["127.0.0.1"])
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sender.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton("127.0.0.1"))
    sender.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
    other = LINK_ALIVE_HEAD[:12] + bytes.fromhex("00112233aabbccdd") + b"\x00" * 8
    deadline = time.monotonic() + 3.0
    snap = None
    while time.monotonic() < deadline:
        sender.sendto(b"not link at all, 20+ bytes long", (group, port))
        sender.sendto(other, (group, port))
        time.sleep(0.1)
        snap = listener.snapshot({"lo0": [("127.0.0.1", "255.0.0.0")]})
        if snap.own_nodes:
            break
    sender.close()
    assert snap is not None and snap.listening, snap
    # From this laptop's own address: counted as its own Link node, not as a peer.
    assert snap.own_nodes == ["00112233aabbccdd"], snap
    assert snap.nodes_by_device == {} and snap.unmatched_nodes == []


def _hear_own_loopback_node(snapshot: Callable[[LinkReachListener], LinkReachSnapshot]) -> LinkReachSnapshot:
    """Send one Link datagram from 127.0.0.1 to a private group and return ``snapshot`` once it is heard."""
    group, port = "239.255.41.42", random.randint(40000, 49999)
    listener = LinkReachListener(group=group, port=port)
    listener.start()
    listener.join(["127.0.0.1"])
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sender.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton("127.0.0.1"))
    sender.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
    datagram = LINK_ALIVE_HEAD[:12] + bytes.fromhex("0011223344556677") + b"\x00" * 8
    deadline = time.monotonic() + 3.0
    snap = snapshot(listener)
    while time.monotonic() < deadline:
        sender.sendto(datagram, (group, port))
        time.sleep(0.1)
        snap = snapshot(listener)
        if snap.own_nodes or snap.unmatched_nodes:
            break
    sender.close()
    return snap


def test_own_link_node_heard_on_an_unclassified_interface_is_own_not_another_host() -> None:
    """B2BNET-15: Link's multicast looped back on a tunnel (wg0, tailscale0: not a Link LAN path,
    so not in the interface census) still comes from THIS host. Counted as another host, it made
    both laptops read local_network_blocked over WireGuard and kept the Link relay off."""
    # Control: the census alone (the tunnel absent from it) misreads the own node as another host.
    blind = _hear_own_loopback_node(lambda listener: listener.snapshot({}))
    assert blind.unmatched_nodes == ["0011223344556677"] and blind.own_nodes == [], blind
    # Every local address counts as own, census or not.
    seen = _hear_own_loopback_node(lambda listener: listener.snapshot({}, own_ips=["127.0.0.1"]))
    assert seen.own_nodes == ["0011223344556677"], seen
    assert seen.unmatched_nodes == [] and seen.nodes_by_device == {}, seen


def test_local_ipv4_addresses_lists_every_interface_including_ones_link_does_not_classify() -> None:
    addresses = lt.local_ipv4_addresses()
    assert "127.0.0.1" in addresses, addresses  # loopback: never a Link LAN path, always this host
    classified = {ip for iface, _kind in lt.up_interfaces(link_routes._hardware_ports()) for ip in iface.ipv4}
    assert classified <= set(addresses), (classified, addresses)
