"""Pure mapping tests for Polar subscription status to entitlement standing.

[if] an active Polar subscription does not read as active [then] broken, [else stop].
"""

from __future__ import annotations

import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from apps.entitlements import EntitlementProviderError
from apps.entitlements.polar import PolarError, state_of
from tests.entitlements.polar_source_test_support import (
    NOW,
    OTHER_PRODUCT,
    _standing,
    _sub,
)

pytestmark = pytest.mark.requirement("CSPAY-01")


@pytest.mark.parametrize(
    ("status", "expected"),
    [("active", "active"), ("trialing", "active"), ("past_due", "past_due")],
)
def test_paying_statuses_map_to_service(status: str, expected: str) -> None:
    found = _standing([_sub(status)])
    assert found is not None and found.state == expected and found.quota is None


@pytest.mark.parametrize("status", ["incomplete", "incomplete_expired"])
def test_a_never_paid_subscription_grants_nothing(status: str) -> None:
    assert _standing([_sub(status)]) is None


def test_no_subscription_is_no_record_not_a_guess() -> None:
    assert _standing([]) is None


@pytest.mark.parametrize("status", ["canceled", "unpaid", "paused"])
def test_a_lapse_is_read_only_inside_the_window_and_archived_after(status: str) -> None:
    inside = _standing([_sub(status, ended=NOW - timedelta(days=89))])
    outside = _standing([_sub(status, ended=NOW - timedelta(days=90))])
    assert inside is not None and inside.state == "read_only"
    assert outside is not None and outside.state == "archived"


def test_a_lapse_with_no_end_date_falls_back_to_period_end() -> None:
    sub = _sub("canceled")
    sub["current_period_end"] = (NOW - timedelta(days=200)).isoformat()
    found = _standing([sub])
    assert found is not None and found.state == "archived"


def test_the_best_subscription_wins() -> None:
    subs = [_sub("canceled", ended=NOW - timedelta(days=400)), _sub("past_due"), _sub("active")]
    found = _standing(subs)
    assert found is not None and found.state == "active"


def test_a_product_for_another_feature_is_ignored() -> None:
    assert _standing([_sub("active", product=OTHER_PRODUCT)]) is None


def test_an_unknown_status_is_refused_not_guessed() -> None:
    with pytest.raises(PolarError, match="does not know"):
        state_of(_sub("frozen"), NOW, 90)


@pytest.mark.parametrize("status", [["active"], {"value": "active"}, None, 1])
def test_a_status_that_is_not_a_string_is_refused_not_a_type_error(status: object) -> None:
    sub = {**_sub("active"), "status": status}
    with pytest.raises(PolarError, match="does not know"):
        state_of(sub, NOW, 90)


def test_a_naive_timestamp_is_refused() -> None:
    sub = _sub("canceled")
    sub["ended_at"] = "2026-10-01T00:00:00"
    with pytest.raises(PolarError, match="UTC offset"):
        state_of(sub, NOW, 90)


def test_polar_errors_are_provider_errors_so_the_gate_answers_503() -> None:
    assert issubclass(PolarError, EntitlementProviderError)


_REPO_ROOT = Path(__file__).resolve().parents[2]


def test_mapping_can_be_imported_without_loading_the_http_client() -> None:
    # This module already imports apps.entitlements.polar, so check the import
    # isolation in a fresh interpreter where nothing has loaded the client yet.
    code = (
        "import sys\n"
        "import apps.entitlements.polar_mapping\n"
        "assert 'apps.entitlements.polar' not in sys.modules, 'polar_mapping loaded the HTTP client'\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
