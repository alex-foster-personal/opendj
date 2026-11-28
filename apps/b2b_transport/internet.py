"""B2BNET-01..04: the internet adapter. Pair by code through the relay, then a sealed door channel.

ADR-0145-b2b-internet-collab, "Connectivity". The relay (``cloud--b2b-relay/``) is a Cloudflare
Durable Object rendezvous plus a dumb pipe. This module is its only client:

1. **Pairing** (``InternetInvite`` / ``join_over_relay``): the inviter asks the relay for a
   public nameplate and shows ``<nameplate>-K7Q-4MX``. The joiner finds the room by nameplate
   only; the 6 characters go into the same SPAKE2 exchange the LAN uses (``b2b_pairing``) and
   never reach the relay. The relay caps SPAKE2 attempts per nameplate at 5, and so does the
   inviter's own ``Invite``. The long-lived token and a random 256-bit room id travel sealed.
2. **Session** (``DoorChannel``): at every connect, a Noise ``NNpsk0`` handshake keyed by the
   token (``noise``) gives fresh per-direction keys. Door messages (``door``) ride as sealed
   frames with explicit counters and a replay window. The relay sees sizes and timing only.
   A door message bigger than one relay frame (64 KiB) is split across sealed fragments and
   reassembled; one over ``MAX_DOOR_MESSAGE_BYTES`` is refused locally with 413 (B2BNET-08).

Configuration is explicit: the relay URL comes from ``MDT_B2B_RELAY_URL`` and there is no
default; anything that needs it fails with ``relay_unconfigured`` when it is unset.
"""

from __future__ import annotations

from apps.b2b_transport.internet_door import DoorChannel, Hello, Server, with_peer
from apps.b2b_transport.internet_pairing import (
    InternetInvite,
    InternetPairing,
    InviteState,
    format_internet_code,
    join_over_relay,
    load_internet_pairing,
    parse_internet_code,
    save_internet_pairing,
)
from apps.b2b_transport.internet_relay import (
    CONNECT_TIMEOUT_S,
    DOOR_FRAGMENT_BYTES,
    FRAME_DATA,
    FRAME_HANDSHAKE_1,
    FRAME_HANDSHAKE_2,
    FRAGMENT_LAST,
    FRAGMENT_MORE,
    HANDSHAKE_RETRY_S,
    INTERNET_PAIRING_FILE,
    MAX_DOOR_MESSAGE_BYTES,
    PAIRING_LEG_TIMEOUT_S,
    PROTOCOL_VERSION,
    RECONNECT_BACKOFF_S,
    RELAY_EXPIRED_REASON,
    RELAY_URL_ENV,
    Role,
    relay_url,
)

__all__ = [
    "CONNECT_TIMEOUT_S",
    "DOOR_FRAGMENT_BYTES",
    "DoorChannel",
    "FRAME_DATA",
    "FRAME_HANDSHAKE_1",
    "FRAME_HANDSHAKE_2",
    "FRAGMENT_LAST",
    "FRAGMENT_MORE",
    "HANDSHAKE_RETRY_S",
    "Hello",
    "INTERNET_PAIRING_FILE",
    "InternetInvite",
    "InternetPairing",
    "InviteState",
    "MAX_DOOR_MESSAGE_BYTES",
    "PAIRING_LEG_TIMEOUT_S",
    "PROTOCOL_VERSION",
    "RECONNECT_BACKOFF_S",
    "RELAY_EXPIRED_REASON",
    "RELAY_URL_ENV",
    "Role",
    "Server",
    "format_internet_code",
    "join_over_relay",
    "load_internet_pairing",
    "parse_internet_code",
    "relay_url",
    "save_internet_pairing",
    "with_peer",
]
