"""Delivery entry point for concrete B2B HTTP and socket implementations."""

from __future__ import annotations

from apps.b2b_transport.channel import (
    ChannelUnreachable,
    InternetChannel,
    LanChannel,
)
from apps.b2b_transport.channel import (
    PairedChannel as HttpPairedChannel,
)
from apps.b2b_transport.contract_channel import SealedChannelSession
from apps.b2b_transport.datagram import DatagramError, DatagramSocket
from apps.b2b_transport.internet_service import InternetService

__all__ = [
    "ChannelUnreachable",
    "DatagramError",
    "DatagramSocket",
    "HttpPairedChannel",
    "InternetChannel",
    "InternetService",
    "LanChannel",
    "SealedChannelSession",
]
