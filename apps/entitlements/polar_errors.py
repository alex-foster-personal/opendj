"""Errors shared by Polar's HTTP client and pure subscription mapping."""

from __future__ import annotations

from apps.entitlements.resolver import EntitlementProviderError


class PolarError(EntitlementProviderError):
    """Polar could not answer, or answered something this module refuses to read.

    A subclass of the provider error so the hub gate answers it as 503
    ``SYNC_ENTITLEMENT_PROVIDER`` rather than a 500.
    """


__all__ = ["PolarError"]
