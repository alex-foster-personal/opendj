"""Polar HTTP client, portal, and published API contract tests.

[if] an unknown subscription status is guessed into a state [then] broken, [else stop].
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.entitlements.polar import (
    _KEEP_FIELDS,
    KNOWN_STATUSES,
    POLAR_API_VERSION,
    REFRESH_AFTER_S,
    PolarClient,
    PolarError,
    PolarNoCustomer,
    PolarUnavailable,
)
from tests.entitlements.polar_source_test_support import (
    CAPTURED,
    CAPTURED_SHA256,
    FEATURE,
    NOW,
    PORTAL_CAPTURED,
    PORTAL_CAPTURED_SHA256,
    SUBJECT,
    Clock,
    Fetch,
    _config,
    _contract,
    _page,
    _paged_client,
    _portal_client,
    _source,
    _sub,
)

pytestmark = pytest.mark.requirement("CSPAY-01")


def test_the_client_reads_a_response_captured_from_real_polar(tmp_path: Path) -> None:
    body = (CAPTURED / "subscriptions-unknown-customer.json").read_bytes()
    assert hashlib.sha256(body).hexdigest() == CAPTURED_SHA256
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=body, headers={"content-type": "application/json"})

    config = _config(tmp_path, server="production")
    client = PolarClient(config, transport=httpx.MockTransport(answer))
    assert client.subscriptions(SUBJECT) == []
    (request,) = seen
    assert str(request.url).startswith("https://api.polar.sh/v1/subscriptions/?")
    assert dict(request.url.params) == {"external_customer_id": SUBJECT, "limit": "100", "page": "1"}
    assert request.headers["authorization"] == "Bearer polar_oat_test"
    assert request.headers["polar-version"] == POLAR_API_VERSION == "2026-10"
    assert json.loads(body) == {"items": [], "pagination": {"total_count": 0, "max_page": 0}}


@pytest.mark.requirement("CSPAY-03")
def test_the_portal_reads_polars_captured_answer_for_an_owner_never_billed(tmp_path: Path) -> None:
    """[if] portal sees Polar 422 for unknown customer [then] PolarNoCustomer, [else stop]."""
    body = (PORTAL_CAPTURED / "customer-session-unknown-customer.json").read_bytes()
    assert hashlib.sha256(body).hexdigest() == PORTAL_CAPTURED_SHA256
    seen: list[httpx.Request] = []
    with pytest.raises(PolarNoCustomer, match="no customer"):
        _portal_client(tmp_path, 422, body, seen).customer_portal_url(SUBJECT)
    (request,) = seen
    assert request.method == "POST"
    assert str(request.url) == "https://api.polar.sh/v1/customer-sessions/"
    assert json.loads(request.content) == {"external_customer_id": SUBJECT}
    assert request.headers["polar-version"] == POLAR_API_VERSION


@pytest.mark.requirement("CSPAY-03")
def test_any_other_portal_refusal_is_not_read_as_no_customer(tmp_path: Path) -> None:
    """[if] portal 422 is not the unknown-customer shape [then] not PolarNoCustomer, [else stop]."""
    other = json.dumps(
        {
            "error": "PolarRequestValidationError",
            "detail": [
                {"loc": ["body", "customer_id"], "msg": "Customer does not exist."},  # right words, other field
                {"loc": ["body", "external_customer_id"], "msg": "Input should be a valid string"},
            ],
        }
    ).encode()
    with pytest.raises(PolarError) as raised:
        _portal_client(tmp_path, 422, other, []).customer_portal_url(SUBJECT)
    assert not isinstance(raised.value, PolarNoCustomer)
    with pytest.raises(PolarUnavailable):
        _portal_client(tmp_path, 503, b"{}", []).customer_portal_url(SUBJECT)


# ----- Polar's own published contract ------------------------------------
# No subscriber exists yet to capture a real successful list answer from (the
# organization has none, and no sandbox org exists). Polar does publish an API
# description and an API changelog. The facts this module depends on were read
# from them and recorded in our own words (field names, types, statuses,
# pagination, what changed between versions); neither document is copied. The
# fields, statuses and list shape the module reads, and the hand-written
# subscriptions this suite feeds the source, are checked against those facts.


def test_the_recorded_contract_holds_for_the_version_the_client_sends() -> None:
    """Polar publishes its API description as 2026-04; the client sends 2026-10.

    Polar's changelog says what changed between them, and none of it is
    subscriptions. Moving the pin fails here until the next version is read
    the same way.
    """
    contract = _contract()
    assert contract["openapi"]["api_version"] == "2026-04"
    changelog = contract["changelog"]
    assert (changelog["from"], changelog["to"]) == ("2026-04", POLAR_API_VERSION)
    assert changelog["subscriptions_changed"] is False


def test_every_field_the_mapping_reads_is_one_polar_always_sends() -> None:
    fields = _contract()["subscription_fields"]
    assert set(fields) == set(_KEEP_FIELDS)
    assert all(field["always_sent"] for field in fields.values())


def test_the_statuses_the_module_knows_are_exactly_polars() -> None:
    assert frozenset(_contract()["subscription_statuses"]) == KNOWN_STATUSES


def test_the_list_answer_is_read_by_polars_published_names() -> None:
    listing = _contract()["list_subscriptions"]
    assert listing["query_parameters_the_client_sends_exist"] is True
    assert listing["response_required"] == ["items", "pagination"]
    assert listing["pagination_required"] == ["max_page", "total_count"]
    assert listing["pagination_types"] == {"max_page": "integer", "total_count": "integer"}


@pytest.mark.parametrize("status", sorted(KNOWN_STATUSES))
def test_the_suites_subscriptions_have_polars_published_shape(status: str) -> None:
    fields = _contract()["subscription_fields"]
    sub = _sub(status, ended=NOW)
    for name, field in fields.items():
        value = sub[name]
        assert ("null" if value is None else "string") in field["types"], (name, value)
        if value is not None and field["date_time"]:
            assert datetime.fromisoformat(value).tzinfo is not None, (name, value)
    assert sub["status"] in _contract()["subscription_statuses"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"items": ["oops"], "pagination": {"total_count": 1, "max_page": 1}}, "non-object item"),
        ({"items": [], "pagination": {"total_count": 0}}, "max_page"),
        ({"items": [], "pagination": {"total_count": 0, "max_page": "2"}}, "max_page"),
        ({"items": [], "pagination": {"max_page": 0}}, "total_count"),
        ({"items": [], "pagination": {"total_count": True, "max_page": 0}}, "total_count"),
        ({"items": [], "pagination": {"total_count": 1, "max_page": 0}}, "total_count 1"),
        ({"items": [{"id": "a"}, {"id": "b"}], "pagination": {"total_count": 1, "max_page": 1}}, "total_count 1"),
        ({"items": [{"id": ["a"]}], "pagination": {"total_count": 1, "max_page": 1}}, "no string id"),
        ({"items": [{"id": {"a": 1}}], "pagination": {"total_count": 1, "max_page": 1}}, "no string id"),
        ({"items": [{"status": "active"}], "pagination": {"total_count": 1, "max_page": 1}}, "no string id"),
        ({"items": [{"id": ""}], "pagination": {"total_count": 1, "max_page": 1}}, "no string id"),
    ],
)
def test_a_malformed_list_page_is_a_provider_error(tmp_path: Path, body: dict[str, Any], message: str) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    client = PolarClient(_config(tmp_path), transport=httpx.MockTransport(answer))
    with pytest.raises(PolarError, match=message):
        client.subscriptions(SUBJECT)


def test_more_than_twenty_full_pages_is_refused_not_read_partially(tmp_path: Path) -> None:
    """CSPAY-01's stated bound: past 2,000 subscriptions the answer is a 503, never a partial list."""
    total = 21 * 100
    pages = [
        {"items": [{"id": f"s{p}-{n}"} for n in range(100)], "pagination": {"total_count": total, "max_page": 21}}
        for p in range(21)
    ]
    with pytest.raises(PolarError, match="more than 20 pages"):
        _paged_client(tmp_path, pages).subscriptions(SUBJECT)
    # Control: the same rows in 20 pages are read whole.
    pages = [
        {"items": [{"id": f"s{p}-{n}"} for n in range(100)], "pagination": {"total_count": 2000, "max_page": 20}}
        for p in range(20)
    ]
    assert len(_paged_client(tmp_path, pages).subscriptions(SUBJECT)) == 2000


@pytest.mark.parametrize(
    ("pages", "message"),
    [
        ([_page(["a"], 2), _page(["c", "d"], 3)], "changed while paging"),
        ([_page(["a"], 2), _page(["a"], 2)], "repeated a subscription id"),
    ],
)
def test_a_list_that_shifts_between_pages_is_refused(tmp_path: Path, pages: list[dict[str, Any]], message: str) -> None:
    with pytest.raises(PolarError, match=message):
        _paged_client(tmp_path, pages).subscriptions(SUBJECT)
    # Control: the same two pages, consistent, are read whole.
    whole = _paged_client(tmp_path, [_page(["a"], 2), _page(["b"], 2)]).subscriptions(SUBJECT)
    assert [s["id"] for s in whole] == ["a", "b"]


@pytest.mark.parametrize(
    "failure",
    [PolarError("Polar subscriptions list answered HTTP 401: bad token"), PolarError("unknown status")],
)
def test_only_an_outage_falls_back_to_the_snapshot(tmp_path: Path, failure: PolarError) -> None:
    fetch, clock = Fetch([_sub("active")]), Clock()
    source = _source(tmp_path, fetch, clock)
    source.standing(SUBJECT, FEATURE)
    clock.now += REFRESH_AFTER_S + 1
    fetch.fail = failure
    with pytest.raises(PolarError):
        source.standing(SUBJECT, FEATURE)
    fetch.fail = PolarUnavailable("Polar subscriptions list answered HTTP 503")  # control: an outage is covered
    found = source.standing(SUBJECT, FEATURE)
    assert found is not None and found.state == "active"


@pytest.mark.parametrize(
    ("status", "retryable"), [(400, False), (401, False), (404, False), (408, True), (429, True), (503, True)]
)
def test_the_client_marks_only_retryable_answers_as_unavailable(status: int, retryable: bool) -> None:
    client = PolarClient(
        _config(Path("/nonexistent")),
        transport=httpx.MockTransport(lambda request: httpx.Response(status, text="nope")),
    )
    with pytest.raises(PolarError) as raised:
        client.subscriptions(SUBJECT)
    assert isinstance(raised.value, PolarUnavailable) is retryable
