"""Shared B2B test precondition: a host whose Bonjour cannot publish, named honestly.

Creating an invite and listing this laptop nearby both REQUIRE an mDNS advert (B2BPAIR-02,
B2BNEAR-02): a code with no advert is one no joiner can find. B2BPAIR-09 pins what such a
host answers instead, ``mdns_unavailable`` with the responder's own reason. Tests that need
an open invite or a listing assert that answer on such a host (Linux with no Avahi client,
or a client whose daemon is not running, like the GitHub runners) rather than mocking the
publish, and a Mac may never take that branch: macOS always ships ``/usr/bin/dns-sd``.
"""

from __future__ import annotations

import sys

from apps.b2b_pairing import b2b_mdns

NO_CLIENT_REASON = "is not available on this machine"
AVAHI_CLIENTS = (b2b_mdns.AVAHI_PUBLISH, b2b_mdns.AVAHI_BROWSE)


def assert_bonjour_unavailable_here(code: str, message: str) -> None:
    """[if] a refusal blamed on Bonjour comes from a host where Bonjour works, or hides the reason [then] fail."""
    assert sys.platform != "darwin", f"macOS has {b2b_mdns.DNS_SD}, so Bonjour must work here: got {code}: {message}"
    assert code == "mdns_unavailable", f"{code}: {message}"
    if b2b_mdns.available():  # a client is installed, so its daemon refused: Avahi's own words
        assert message.startswith(AVAHI_CLIENTS), f"Avahi's reason is missing: {message}"
    else:
        assert NO_CLIENT_REASON in message, f"no mDNS client here, but the reason does not say so: {message}"
