"""Pure Polar subscription status -> lifecycle mapping.

Separated from :mod:`apps.entitlements.polar` so the HTTP client and snapshot
stay in the public entry module callers import. Mapping helpers raise
:class:`~apps.entitlements.polar_errors.PolarError`, shared with the HTTP
client without importing the client module.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from apps.entitlements.lifecycle import LifecycleState
from apps.entitlements.polar_errors import PolarError
from apps.entitlements.source import Standing

_ACTIVE = frozenset({"active", "trialing"})
_PAST_DUE = frozenset({"past_due"})
_LAPSED = frozenset({"canceled", "unpaid", "paused"})
_NEVER_PAID = frozenset({"incomplete", "incomplete_expired"})
KNOWN_STATUSES: frozenset[str] = _ACTIVE | _PAST_DUE | _LAPSED | _NEVER_PAID

#: Best first: when a subject holds several subscriptions for one feature,
#: the one that grants the most wins.
_RANK: dict[LifecycleState, int] = {"active": 3, "past_due": 2, "read_only": 1, "archived": 0}


def _granted_features(raw: Mapping[str, str | Sequence[str]]) -> dict[str, tuple[str, ...]]:
    """Normalize ``product -> feature`` / ``product -> [features]`` to ``product -> tuple``.

    Both forms are accepted so an existing one-feature ``MDT_POLAR_PRODUCTS`` table keeps
    working verbatim, while the CloudSync product can grant ``cloudsync.hosted_hub`` AND
    ``pluginstore.access`` without a second product id (the launch plan sells them together).
    A feature listed twice under one product is a configuration mistake, not a second grant.
    """
    normalized: dict[str, tuple[str, ...]] = {}
    for product, grants in raw.items():
        if not (isinstance(product, str) and product.strip()):
            raise ValueError(f"empty Polar product id in {product!r}")
        if isinstance(grants, str):
            features: tuple[str, ...] = (grants,)
        elif isinstance(grants, (list, tuple)):
            features = tuple(grants)
        else:
            # Config validation deliberately exposes every malformed map as ValueError.
            raise ValueError(  # noqa: TRY004
                f"product {product!r} must map to a feature id or a list of them, got {grants!r}"
            )
        if not features:
            raise ValueError(f"product {product!r} grants no feature")
        for feature in features:
            if not (isinstance(feature, str) and feature.strip()):
                raise ValueError(f"empty feature id in {product!r} -> {grants!r}")
        if len(set(features)) != len(features):
            raise ValueError(f"product {product!r} lists a feature twice: {grants!r}")
        normalized[product] = features
    return normalized


def _parse_time(raw: object, field: str) -> datetime | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise PolarError(f"subscription.{field} must be an ISO date-time or null, got {raw!r}")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PolarError(f"subscription.{field} is not an ISO date-time: {raw!r}") from exc
    if parsed.tzinfo is None:
        raise PolarError(f"subscription.{field} carries no UTC offset: {raw!r}")
    return parsed


def _lapsed_state(sub: Mapping[str, Any], now: datetime, read_only_days: int) -> LifecycleState:
    ended = _parse_time(sub.get("ended_at"), "ended_at") or _parse_time(
        sub.get("current_period_end"), "current_period_end"
    )
    if ended is None:
        # The read-only window cannot be measured without an end, so refuse rather than grant it forever.
        raise PolarError(
            f"subscription {sub.get('id')!r} is {sub.get('status')!r} with neither ended_at nor current_period_end"
        )
    if sub.get("status") == "canceled" and ended > now:
        # Canceled before the period it already paid for ran out: that period is still owed.
        return "active"
    if now - ended < timedelta(days=read_only_days):
        return "read_only"
    return "archived"


def _product_id(sub: Mapping[str, Any]) -> str:
    product = sub.get("product_id")
    if not (isinstance(product, str) and product.strip()):
        raise PolarError(f"subscription {sub.get('id')!r} has no product_id: {product!r}")
    return product


def state_of(sub: Mapping[str, Any], now: datetime, read_only_days: int) -> LifecycleState | None:
    """One subscription's lifecycle state, or None when it never granted anything."""
    _product_id(sub)
    status = sub.get("status")
    if not isinstance(status, str) or status not in KNOWN_STATUSES:  # A list or object is unhashable.
        raise PolarError(
            f"subscription {sub.get('id')!r} has status {status!r}, which this "
            f"module does not know (known: {sorted(KNOWN_STATUSES)}). Refusing to "
            "guess a lifecycle state; extend apps/entitlements/polar.py."
        )
    if status in _ACTIVE:
        return "active"
    if status in _PAST_DUE:
        return "past_due"
    if status in _NEVER_PAID:
        return None
    return _lapsed_state(sub, now, read_only_days)


def standing_from_subscriptions(
    subscriptions: Sequence[Mapping[str, Any]],
    *,
    feature_id: str,
    product_features: Mapping[str, str | Sequence[str]],
    now: datetime,
    read_only_days: int,
) -> Standing | None:
    """The best standing ``subscriptions`` grant for ``feature_id``, or None.

    Quota is None (unlimited): the hosted hub is a boolean feature today, and
    byte metering (``cloudsync.hosted_assets``) is not built.
    """
    # Accept the raw (string-valued) table too: this function is the unit under test for
    # the mapping, and normalizing keeps "one product, several features" working there.
    grants = _granted_features(product_features)
    best: LifecycleState | None = None
    for sub in subscriptions:
        if feature_id not in grants.get(_product_id(sub), ()):
            continue
        state = state_of(sub, now, read_only_days)
        if state is not None and (best is None or _RANK[state] > _RANK[best]):
            best = state
    return None if best is None else Standing(best, None)
