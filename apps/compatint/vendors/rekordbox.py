"""Rekordbox desktop and mobile release discovery from captured listings."""

from __future__ import annotations

from apps.compatint.schema import VendorChannel, VendorChannelDiscoveryResult
from apps.compatint.vendors import VendorAdapterSpec, register_vendor
from apps.compatint.vendors._listing import discover_listing_channel

VENDOR_NAME = "rekordbox"
CHANNELS: tuple[VendorChannel, ...] = ("desktop", "mobile")


def discover_rekordbox_channel(
    channel: VendorChannel,
    html: str,
    source: str,
) -> VendorChannelDiscoveryResult:
    return discover_listing_channel(VENDOR_NAME, channel, html, source)


register_vendor(
    VendorAdapterSpec(
        name=VENDOR_NAME,
        channels=CHANNELS,
        discover_channel=discover_rekordbox_channel,
        discovers_from_capture=True,
    )
)
