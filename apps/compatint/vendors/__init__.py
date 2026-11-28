"""Closed-vendor discovery adapters registered by name."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from apps.compatint.schema import VendorChannel, VendorChannelDiscoveryResult

_REGISTRY: dict[str, VendorAdapterSpec] = {}


@dataclass(frozen=True, slots=True)
class VendorAdapterSpec:
    name: str
    channels: tuple[VendorChannel, ...]
    discover_channel: Callable[[VendorChannel, str, str], VendorChannelDiscoveryResult]
    discovers_from_capture: bool = True


def validate_vendor_adapter(spec: VendorAdapterSpec) -> None:
    if not spec.name:
        raise ValueError("vendor adapter name is required")
    if not spec.channels:
        raise ValueError(f"{spec.name}: at least one channel is required")
    if not spec.discovers_from_capture:
        raise ValueError(f"{spec.name}: seed-only adapters without captured listing parse are refused")


def register_vendor(spec: VendorAdapterSpec) -> None:
    validate_vendor_adapter(spec)
    if spec.name in _REGISTRY:
        raise ValueError(f"duplicate vendor adapter: {spec.name}")
    _REGISTRY[spec.name] = spec


def all_vendors() -> tuple[VendorAdapterSpec, ...]:
    return tuple(sorted(_REGISTRY.values(), key=lambda s: s.name))


def ensure_vendor_adapters_loaded() -> None:
    if "rekordbox" in _REGISTRY and "djay" in _REGISTRY:
        return
    import apps.compatint.vendors.djay as _djay_adapter
    import apps.compatint.vendors.rekordbox as _rekordbox_adapter

    assert _djay_adapter and _rekordbox_adapter
