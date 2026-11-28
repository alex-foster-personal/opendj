"""Polar as the hosted hub's entitlement source (ADR polar-billing-cloudsync).

The mapping is pure and is driven with subscription objects in the shape
Polar's ``GET /v1/subscriptions/`` documents. The cache and outage rules drive
the real :class:`PolarEntitlementSource` with an injected fetch, so no test
here needs the network. The live round trip against Polar's SANDBOX (BILL-07)
runs only when ``POLAR_SANDBOX_ACCESS_TOKEN`` is set.

- [if] an active Polar subscription does not read as active [then] broken, [else stop].
- [if] a lapsed subscription is archived inside its read-only window [then] broken, [else stop].
- [if] a Polar outage cuts off a subject with a fresh-enough snapshot [then] broken, [else stop].
- [if] an unknown subscription status is guessed into a state [then] broken, [else stop].
- [if] a snapshot from another Polar server or token stands in for this one [then] broken, [else stop].

Sibling modules hold the tests; this file is the public import surface (issue
#11015, parent #1390).
"""

from __future__ import annotations

pytest_plugins = ["tests.entitlements.polar_source_test_support"]

from tests.entitlements.polar_source_test_support import (  # noqa: E402, F401
    CAPTURED,
    CAPTURED_SHA256,
    CONTRACT,
    CONTRACT_SHA256,
    Clock,
    FEATURE,
    Fetch,
    NOW,
    OTHER_PRODUCT,
    PORTAL_CAPTURED,
    PORTAL_CAPTURED_SHA256,
    PRODUCT,
    SUBJECT,
    _config,
    _contract,
    _page,
    _paged_client,
    _portal_client,
    _source,
    _standing,
    _sub,
)

__all__ = [
    "CAPTURED",
    "CAPTURED_SHA256",
    "CONTRACT",
    "CONTRACT_SHA256",
    "Clock",
    "FEATURE",
    "Fetch",
    "NOW",
    "OTHER_PRODUCT",
    "PORTAL_CAPTURED",
    "PORTAL_CAPTURED_SHA256",
    "PRODUCT",
    "SUBJECT",
    "_config",
    "_contract",
    "_page",
    "_paged_client",
    "_portal_client",
    "_source",
    "_standing",
    "_sub",
]
