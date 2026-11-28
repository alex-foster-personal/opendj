"""PLUG-13651: terms-compliant browser helper policy gate (issue #11256).

[if] a browser helper breaks quota, scrape, purchase, or initiation rules [then] it is refused, [else stop].
"""

from __future__ import annotations

import pytest

from apps.plugins.browser_helper import BrowserHelperError, BrowserHelperRequest, validate_browser_helper
from apps.plugins.providers import ProviderError, refuse_advertised_stable_api

pytestmark = pytest.mark.requirement("PLUG-13651")

_VALID = BrowserHelperRequest(
    provider_id="opendj.soundstripe",
    capability_kind="browser-only",
    action="user_search",
    user_initiated=True,
)


def test_a_valid_user_initiated_browser_search_returns_provenance() -> None:
    """[if] a user-initiated public-browse search is allowed [then] provenance is returned, [else stop]."""
    prov = validate_browser_helper(
        _VALID.model_copy(update={"capability_kind": "public browse", "action": "signup_guide"})
    )
    assert prov.user_initiated is True
    assert prov.action == "signup_guide"
    assert prov.store_surface == "public-browse"


def test_browser_helper_refuses_retry_before_retry_after_elapses() -> None:
    """[if] retry-after has not elapsed [then] the helper refuses another attempt, [else stop]."""
    req = _VALID.model_copy(update={"retry_after_s": 60, "wait_elapsed_s": 10.0})
    with pytest.raises(BrowserHelperError, match="retry-after"):
        validate_browser_helper(req)


def test_browser_helper_refuses_account_rotation() -> None:
    """[if] account rotation is requested [then] the helper refuses, [else stop]."""
    with pytest.raises(BrowserHelperError, match="rotation"):
        validate_browser_helper(_VALID.model_copy(update={"rotate_account": True}))


def test_browser_helper_refuses_private_catalog_scraping() -> None:
    """[if] private catalog scraping is requested [then] the helper refuses, [else stop]."""
    with pytest.raises(BrowserHelperError, match="private catalog"):
        validate_browser_helper(_VALID.model_copy(update={"scrape_private_catalog": True}))


def test_browser_helper_refuses_purchase_automation() -> None:
    """[if] purchase automation is requested [then] the helper refuses, [else stop]."""
    with pytest.raises(BrowserHelperError, match="purchase"):
        validate_browser_helper(_VALID.model_copy(update={"submit_purchase": True}))


def test_browser_helper_refuses_non_user_initiated_runs() -> None:
    """[if] the run was not user-initiated [then] the helper refuses, [else stop]."""
    with pytest.raises(BrowserHelperError, match="user initiation"):
        validate_browser_helper(_VALID.model_copy(update={"user_initiated": False}))


@pytest.mark.parametrize(
    ("actual", "advertised"),
    [("browser-only", "API"), ("public browse", "MCP"), ("browser-only", "stable-api")],
)
def test_browser_only_kinds_must_not_be_advertised_as_stable_api(actual: str, advertised: str) -> None:
    """[if] a browser-only provider is advertised as stable API [then] it is refused, [else stop]."""
    with pytest.raises(ProviderError, match="refusing to advertise"):
        refuse_advertised_stable_api(actual_kind=actual, advertised_kind=advertised)


def test_browser_helper_refuses_stable_api_mislabel_on_request() -> None:
    """[if] a browser helper request advertises stable API [then] validation refuses, [else stop]."""
    bad = _VALID.model_copy(update={"advertised_kind": "API"})
    with pytest.raises(ProviderError, match="refusing to advertise"):
        validate_browser_helper(bad)
