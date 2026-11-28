"""The public B2B transport contract.

The contract is deliberately independent of HTTPX, the concrete pairing channels, and
Ableton Link implementations. Delivery code adapts those implementations to these frozen
values and Protocols.
"""

from __future__ import annotations

from .models import INTERNET_LABEL, ChannelKind, ChannelResponse, ChannelTimeout, InternetState
from .service import ChannelIdentity, ChannelTransportError, PairedChannel

CONTRACT_VERSION = "b2b_transport/1"

__all__ = [
    "CONTRACT_VERSION",
    "INTERNET_LABEL",
    "ChannelIdentity",
    "ChannelKind",
    "ChannelResponse",
    "ChannelTimeout",
    "ChannelTransportError",
    "InternetState",
    "PairedChannel",
]
