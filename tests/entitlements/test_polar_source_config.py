"""Polar config validation, live sandbox, and multi-feature product maps.

[if] a snapshot from another Polar server or token stands in for this one [then] broken, [else stop].
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.entitlements.polar import (
    POLAR_API_VERSION,
    REFRESH_AFTER_S,
    PolarClient,
    PolarEntitlementSource,
    PolarError,
    PolarNoCustomer,
    PolarUnavailable,
    standing_from_subscriptions,
    state_of,
)
from tests.entitlements.polar_source_test_support import (
    FEATURE,
    NOW,
    OTHER_PRODUCT,
    PRODUCT,
    SUBJECT,
    Clock,
    Fetch,
    _config,
    _source,
    _sub,
)

pytestmark = pytest.mark.requirement("CSPAY-01")


def test_a_cancellation_keeps_access_until_the_paid_period_ends() -> None:
    owed = _sub("canceled", current_period_end=(NOW + timedelta(days=3)).isoformat())
    assert state_of(owed, NOW, 90) == "active"
    assert state_of(owed, NOW + timedelta(days=4), 90) == "read_only"  # the read-only window starts at the end
    # Control: an unpaid subscription with a future period end has not paid for it.
    assert state_of(_sub("unpaid"), NOW, 90) == "read_only"


@pytest.mark.parametrize("status", ["canceled", "unpaid", "paused"])
def test_a_lapsed_subscription_without_an_end_is_refused(status: str) -> None:
    sub = _sub(status)
    sub["ended_at"] = sub["current_period_end"] = None
    with pytest.raises(PolarError, match="neither ended_at nor current_period_end"):
        state_of(sub, NOW, 90)


def test_a_row_without_a_product_never_replaces_a_good_snapshot(tmp_path: Path) -> None:
    fetch, clock = Fetch([_sub("active")]), Clock()
    source = _source(tmp_path, fetch, clock)
    source.standing(SUBJECT, FEATURE)
    fetch.answer = [_sub("active", product_id=None)]
    clock.now += REFRESH_AFTER_S + 1
    with pytest.raises(PolarError, match="no product_id"):  # a contract fault is raised, never papered over
        source.standing(SUBJECT, FEATURE)
    fetch.fail = PolarUnavailable("down")  # ...and the good snapshot it refused to overwrite is still there
    found = source.standing(SUBJECT, FEATURE)
    assert found is not None and found.state == "active"


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"access_token": " "}, "token"),
        ({"server": "live"}, "server"),
        ({"product_features": {}}, "at least one"),
        ({"read_only_days": -1}, "read_only_days"),
        ({"read_only_days": 10**9}, "read_only_days"),  # past timedelta: a 500 on the first lapsed row
        ({"success_url": "http://open-dj.com"}, "https"),
        ({"success_url": "https://"}, "host"),
        ({"success_url": "https:///thanks"}, "host"),
    ],
)
def test_config_refuses_every_bad_value(tmp_path: Path, override: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _config(tmp_path, **override)


@pytest.mark.skipif(
    not os.environ.get("POLAR_SANDBOX_ACCESS_TOKEN"),
    reason="BILL-07 live sandbox round trip: set POLAR_SANDBOX_ACCESS_TOKEN and "
    "POLAR_SANDBOX_PRODUCT_ID (a Polar sandbox org) to run it",
)
def test_live_sandbox_round_trip(tmp_path: Path) -> None:  # pragma: no cover - live only
    product = os.environ["POLAR_SANDBOX_PRODUCT_ID"]
    config = _config(
        tmp_path,
        access_token=os.environ["POLAR_SANDBOX_ACCESS_TOKEN"],
        product_features={product: FEATURE},
    )
    client = PolarClient(config)
    subject = f"zz-test-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}"
    assert client.subscriptions(subject) == []
    assert client.create_checkout(subject, FEATURE, email=None).startswith("https://")
    assert PolarEntitlementSource(config).standing(subject, FEATURE) is None
    with pytest.raises(PolarNoCustomer):  # never billed: no portal yet
        client.customer_portal_url(subject)
    # The positive portal path: a sandbox customer for this subject, then its portal session.
    created = httpx.post(
        f"{config.base_url}/v1/customers/",
        json={"external_id": subject, "email": f"{subject}@example.com"},
        headers={"Authorization": f"Bearer {config.access_token}", "Polar-Version": POLAR_API_VERSION},
        timeout=30,
    )
    assert created.status_code == 201, created.text
    assert client.customer_portal_url(subject).startswith("https://")


# ----- CSPAY-07: one product may grant several features ----------------------


@pytest.mark.requirement("CSPAY-07")
def test_the_string_form_stays_one_feature(tmp_path: Path) -> None:
    """[if] product map uses a string feature [then] it normalizes to one tuple, [else stop]."""
    config = _config(tmp_path)
    assert config.product_features == {PRODUCT: (FEATURE,)}
    assert config.products_for(FEATURE) == [PRODUCT]


@pytest.mark.requirement("CSPAY-07")
def test_one_product_grants_every_feature_it_lists(tmp_path: Path) -> None:
    """[if] one product lists several features [then] each grants active standing, [else stop]."""
    config = _config(tmp_path, product_features={PRODUCT: [FEATURE, "pluginstore.access"]})
    assert config.product_features == {PRODUCT: (FEATURE, "pluginstore.access")}
    assert config.products_for("pluginstore.access") == [PRODUCT]
    for feature in (FEATURE, "pluginstore.access"):
        found = standing_from_subscriptions(
            [_sub("active")],
            feature_id=feature,
            product_features=config.product_features,
            now=NOW,
            read_only_days=90,
        )
        assert found is not None and found.state == "active", feature


@pytest.mark.requirement("CSPAY-07")
def test_a_product_mapped_to_one_feature_grants_no_other(tmp_path: Path) -> None:
    """[if] product maps only one feature [then] other features stay ungranted, [else stop]."""
    config = _config(tmp_path, product_features={PRODUCT: FEATURE, OTHER_PRODUCT: ["pluginstore.access"]})
    held = standing_from_subscriptions(
        [_sub("active", product=PRODUCT)],
        feature_id="pluginstore.access",
        product_features=config.product_features,
        now=NOW,
        read_only_days=90,
    )
    assert held is None
    granted = standing_from_subscriptions(
        [_sub("active", product=OTHER_PRODUCT)],
        feature_id="pluginstore.access",
        product_features=config.product_features,
        now=NOW,
        read_only_days=90,
    )
    assert granted is not None and granted.state == "active"


@pytest.mark.requirement("CSPAY-07")
@pytest.mark.parametrize(
    ("feature_map", "message"),
    [
        ({PRODUCT: []}, "grants no feature"),
        ({PRODUCT: [FEATURE, FEATURE]}, "lists a feature twice"),
        ({PRODUCT: ["  "]}, "empty feature id"),
        ({PRODUCT: 7}, "must map to a feature id"),
        ({"": FEATURE}, "empty Polar product id"),
    ],
)
def test_a_malformed_product_map_is_refused(tmp_path: Path, feature_map: dict[str, Any], message: str) -> None:
    """[if] product_features table is malformed [then] config refuses with message, [else stop]."""
    with pytest.raises(ValueError, match=message):
        _config(tmp_path, product_features=feature_map)
