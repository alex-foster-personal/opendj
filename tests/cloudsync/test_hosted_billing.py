"""Polar billing on a hosted hub: config, the ENFORCE rule, and the routes.

Every hub here is the real sync router on a real migrated sqlite DB, with the
real :class:`PolarEntitlementSource`; only its fetch is injected, so no test
reaches Polar. Checkout and portal need Polar itself, so they are covered for
their refusals here (the portal's no-customer refusal replays Polar's own
captured production answer) and for the URL by the live sandbox test in
``tests/entitlements/test_polar_source.py``.

- [if] a Polar-backed hub starts or serves while credentials are observe-only [then] startup refuses, [else stop].
- [if] a self-hosted hub offers a checkout [then] route returns 409, [else stop].
- [if] refresh reports a standing for a machine whose credential is wrong [then] standing is refused, [else stop].
- [if] a lapsed Polar owner can push through the gate [then] gate blocks, [else stop].
"""

from __future__ import annotations

import functools
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from apps.entitlements.polar import PolarClient, PolarEntitlementSource
from apps.shared.state import machine_identity
from apps.sync_hub import client, entitlement_gate, hosted_config, machine_credentials, service_billing

from .conftest import ENROLL_OWNER_SUB, seed_user
from .enrollment_helpers import http_enroll, mint_grant
from .enrollment_transport import TestClientTransport
from .test_hosted_entitlement_gate import SECOND_EMAIL, SECOND_SUB, _hub_app, _push_empty

pytestmark = pytest.mark.requirement("CSPAY-02")

FEATURE = "cloudsync.hosted_hub"
PRODUCT = "11111111-1111-4111-8111-111111111111"
REFRESH = "/api/v1/sync/billing/refresh"
CHECKOUT = "/api/v1/sync/billing/checkout"
PORTAL = "/api/v1/sync/billing/portal"
PORTAL_CAPTURED = (
    Path(__file__).parents[1] / "entitlements/fixtures/polar-captured-2026-10-16/customer-session-unknown-customer.json"
)
#: The digest the fixture README pins; checked at every use, not only in the polar suite.
PORTAL_CAPTURED_SHA256 = "7ad5013b04986543e27775db004df1dfd76f2c9d4e7b13d9eebcac6d5689f391"


def _polar_env(**overrides: str) -> dict[str, str]:
    env = {
        hosted_config.HOSTED_ENV: "1",
        hosted_config.ENTITLEMENTS_PROVIDER_ENV: "polar",
        hosted_config.POLAR_TOKEN_ENV: "polar_oat_test",
        hosted_config.POLAR_SERVER_ENV: "sandbox",
        hosted_config.POLAR_PRODUCTS_ENV: json.dumps({PRODUCT: FEATURE}),
        hosted_config.POLAR_READ_ONLY_DAYS_ENV: "90",
        hosted_config.POLAR_SUCCESS_URL_ENV: "https://open-dj.com/thanks",
        machine_credentials.MODE_ENV: "enforce",
    }
    env.update(overrides)
    return env


# ----- config ---------------------------------------------------------------


def test_a_complete_polar_env_builds_a_polar_source(tmp_path: Path) -> None:
    config = hosted_config.from_env(_polar_env(), snapshot_dir=tmp_path)
    assert config.hosted and isinstance(config.source, PolarEntitlementSource)
    assert config.describe()["entitlement_provider"] == "polar:sandbox"


@pytest.mark.parametrize(
    "missing",
    [
        hosted_config.POLAR_TOKEN_ENV,
        hosted_config.POLAR_SERVER_ENV,
        hosted_config.POLAR_PRODUCTS_ENV,
        hosted_config.POLAR_READ_ONLY_DAYS_ENV,
        hosted_config.POLAR_SUCCESS_URL_ENV,
    ],
)
def test_every_polar_setting_is_required(tmp_path: Path, missing: str) -> None:
    with pytest.raises(hosted_config.HostedConfigError, match=missing):
        hosted_config.from_env(_polar_env(**{missing: ""}), snapshot_dir=tmp_path)


@pytest.mark.parametrize("mode", ["", "observe"])
def test_polar_refuses_to_start_unless_credentials_are_enforced(tmp_path: Path, mode: str) -> None:
    with pytest.raises(hosted_config.HostedConfigError, match="enforce"):
        hosted_config.from_env(_polar_env(**{machine_credentials.MODE_ENV: mode}), snapshot_dir=tmp_path)


def test_polar_and_a_standings_file_together_are_refused(tmp_path: Path) -> None:
    env = _polar_env(**{hosted_config.ENTITLEMENTS_FILE_ENV: str(tmp_path / "x.json")})
    with pytest.raises(hosted_config.HostedConfigError, match="both"):
        hosted_config.from_env(env, snapshot_dir=tmp_path)


def test_an_unknown_provider_is_refused(tmp_path: Path) -> None:
    env = _polar_env(**{hosted_config.ENTITLEMENTS_PROVIDER_ENV: "stripe"})
    with pytest.raises(hosted_config.HostedConfigError, match="'stripe'"):
        hosted_config.from_env(env, snapshot_dir=tmp_path)


# ----- the routes, against a real hub ---------------------------------------


class Fetch:
    def __init__(self) -> None:
        self.status = "active"
        self.subjects: list[str] = []

    def __call__(self, subject: str) -> list[dict[str, Any]]:
        self.subjects.append(subject)
        return [
            {
                "id": "sub-1",
                "status": self.status,
                "product_id": PRODUCT,
                "ended_at": "2026-10-14T00:00:00+00:00" if self.status == "canceled" else None,
                "current_period_end": "2026-11-14T00:00:00+00:00",
                "canceled_at": None,
            }
        ]


@pytest.fixture
def polar_hub(
    enroll_hub_dir: Path, enroll_spoke_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[tuple[TestClient, str, str, Fetch]]:
    for key, value in _polar_env().items():
        monkeypatch.setenv(key, value)
    fetch = Fetch()
    config = hosted_config.polar_config(dict(_polar_env()), snapshot_dir=tmp_path)
    app = _hub_app(enroll_hub_dir, hosted=True)
    app.state.entitlement_source = PolarEntitlementSource(config, fetch=fetch)
    with TestClient(app) as http:
        enrolled = http_enroll(
            TestClientTransport(http), enroll_spoke_dir, name="spoke", token=mint_grant(enroll_hub_dir)
        )
        credential = enrolled["sync_credential"]
        assert isinstance(credential, str) and credential
        yield http, machine_identity.get_or_create_machine_id(enroll_spoke_dir), credential, fetch


def _bearer(credential: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {credential}"}


def test_refresh_reconciles_the_owner_and_reports_each_feature(polar_hub: Any) -> None:
    http, machine_id, credential, fetch = polar_hub
    response = http.post(REFRESH, json={"machine_id": machine_id}, headers=_bearer(credential))
    assert response.status_code == 200, response.text
    assert response.json() == {
        "provider": "polar:sandbox",
        "standings": [{"feature_id": FEATURE, "state": "active"}],
    }
    assert fetch.subjects == [ENROLL_OWNER_SUB]


#: The second feature one bundle product grants (CSPAY-07).
BUNDLE_SECOND = "pluginstore.access"


def _bundle_source(tmp_path: Path, fetch: Fetch) -> PolarEntitlementSource:
    """A real Polar source whose one product maps to the hub AND the plugin store."""
    env = _polar_env(**{hosted_config.POLAR_PRODUCTS_ENV: json.dumps({PRODUCT: [FEATURE, BUNDLE_SECOND]})})
    return PolarEntitlementSource(hosted_config.polar_config(env, snapshot_dir=tmp_path), fetch=fetch)


@pytest.mark.requirement("CSPAY-07")
def test_refresh_reports_both_features_one_bundle_product_grants(polar_hub: Any, tmp_path: Path) -> None:
    """[if] one product grants two features [then] refresh reports both, [else stop]."""
    http, machine_id, credential, fetch = polar_hub
    http.app.state.entitlement_source = _bundle_source(tmp_path, fetch)
    response = http.post(REFRESH, json={"machine_id": machine_id}, headers=_bearer(credential))
    assert response.status_code == 200, response.text
    assert response.json() == {
        "provider": "polar:sandbox",
        "standings": [
            {"feature_id": FEATURE, "state": "active"},
            {"feature_id": BUNDLE_SECOND, "state": "active"},
        ],
    }
    assert fetch.subjects == [ENROLL_OWNER_SUB]  # one reconcile, not one per feature
    # One subscription is one payment: a lapse moves BOTH features together.
    fetch.status = "canceled"
    response = http.post(REFRESH, json={"machine_id": machine_id}, headers=_bearer(credential))
    assert response.status_code == 200, response.text
    assert [row["state"] for row in response.json()["standings"]] == ["read_only", "read_only"]


@pytest.mark.requirement("CSPAY-07")
def test_checkout_for_either_bundled_feature_offers_the_one_product(
    polar_hub: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a checkout names either feature of the bundle [then] one product is sold, [else stop]."""
    http, machine_id, credential, fetch = polar_hub
    http.app.state.entitlement_source = _bundle_source(tmp_path, fetch)
    sent: list[httpx.Request] = []

    def polar(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(
            201,
            json={"url": "https://checkout.polar.sh/bundle"},
            headers={"content-type": "application/json"},
        )

    monkeypatch.setattr(
        service_billing, "PolarClient", functools.partial(PolarClient, transport=httpx.MockTransport(polar))
    )
    for feature in (FEATURE, BUNDLE_SECOND):
        response = http.post(
            CHECKOUT, json={"machine_id": machine_id, "feature_id": feature}, headers=_bearer(credential)
        )
        assert response.status_code == 200, response.text
        assert response.json()["url"] == "https://checkout.polar.sh/bundle"
    # Both features sell the same single product: a bundle is never split per feature.
    assert [json.loads(request.content)["products"] for request in sent] == [[PRODUCT], [PRODUCT]]


def test_refresh_with_a_wrong_credential_is_refused(polar_hub: Any) -> None:
    http, machine_id, _credential, fetch = polar_hub
    response = http.post(REFRESH, json={"machine_id": machine_id}, headers=_bearer("odjsync_wrong"))
    assert response.status_code == 401
    assert fetch.subjects == []


def test_a_lapsed_polar_owner_cannot_push_but_a_paying_one_can(polar_hub: Any) -> None:
    http, machine_id, credential, fetch = polar_hub
    http.headers.update(_bearer(credential))
    assert _push_empty_ok(http, machine_id)
    fetch.status = "canceled"
    assert http.post(REFRESH, json={"machine_id": machine_id}).json()["standings"][0]["state"] == "read_only"
    refused = _push(http, machine_id)
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "entitlement_not_in_plan"


def test_flipping_to_observe_after_startup_stops_paid_service(polar_hub: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    http, machine_id, credential, _fetch = polar_hub
    monkeypatch.setenv(machine_credentials.MODE_ENV, "observe")
    response = http.post(REFRESH, json={"machine_id": machine_id}, headers=_bearer(credential))
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "SYNC_HOSTED_NOT_ENFORCED"


def test_checkout_for_a_feature_not_sold_is_refused(polar_hub: Any) -> None:
    http, machine_id, credential, _fetch = polar_hub
    response = http.post(
        CHECKOUT,
        json={"machine_id": machine_id, "feature_id": "stems.cloud"},
        headers=_bearer(credential),
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == service_billing.UNKNOWN_FEATURE_CODE


def test_checkout_authenticates_before_revealing_what_is_sold(polar_hub: Any) -> None:
    http, machine_id, _credential, _fetch = polar_hub
    response = http.post(CHECKOUT, json={"machine_id": machine_id, "feature_id": "stems.cloud"})
    assert response.status_code in (401, 403)
    assert "sold" not in response.text


@pytest.mark.requirement("CSPAY-03")
def test_the_portal_for_an_owner_polar_never_billed_is_409(polar_hub: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Polar's real captured 422 for an unknown customer, through the real client and route."""
    http, machine_id, credential, _fetch = polar_hub
    body = PORTAL_CAPTURED.read_bytes()
    assert hashlib.sha256(body).hexdigest() == PORTAL_CAPTURED_SHA256, "the captured portal fixture changed"
    sent: list[httpx.Request] = []

    def polar(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(422, content=body, headers={"content-type": "application/json"})

    monkeypatch.setattr(
        service_billing, "PolarClient", functools.partial(PolarClient, transport=httpx.MockTransport(polar))
    )
    response = http.post(PORTAL, json={"machine_id": machine_id}, headers=_bearer(credential))
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == service_billing.NO_CUSTOMER_CODE
    (request,) = sent
    assert json.loads(request.content) == {"external_customer_id": ENROLL_OWNER_SUB}
    # Control: a Polar outage on the same route is still a 503, not a "no customer".
    monkeypatch.setattr(
        service_billing,
        "PolarClient",
        functools.partial(PolarClient, transport=httpx.MockTransport(lambda _r: httpx.Response(503))),
    )
    response = http.post(PORTAL, json={"machine_id": machine_id}, headers=_bearer(credential))
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == entitlement_gate.PROVIDER_CODE


def test_billing_is_refused_on_a_hub_with_two_owners(
    polar_hub: Any, enroll_hub_dir: Path, enroll_other_spoke_dir: Path
) -> None:
    http, machine_id, credential, fetch = polar_hub
    seed_user(client.state_db_path(enroll_hub_dir), sub=SECOND_SUB, email=SECOND_EMAIL)
    http_enroll(
        TestClientTransport(http),
        enroll_other_spoke_dir,
        name="second-owner-spoke",
        token=mint_grant(enroll_hub_dir, email=SECOND_EMAIL),
    )
    for path, body in (
        (CHECKOUT, {"machine_id": machine_id, "feature_id": FEATURE}),
        (REFRESH, {"machine_id": machine_id}),
    ):
        response = http.post(path, json=body, headers=_bearer(credential))
        assert response.status_code == 503, response.text
        assert response.json()["detail"]["code"] == entitlement_gate.MULTI_OWNER_CODE
    assert fetch.subjects == []  # Polar was never asked


def test_a_self_hosted_hub_sells_nothing(enroll_hub_dir: Path) -> None:
    with TestClient(_hub_app(enroll_hub_dir, hosted=None)) as http:
        response = http.post(CHECKOUT, json={"machine_id": "m", "feature_id": FEATURE})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == service_billing.NOT_CONFIGURED_CODE


def _push(http: TestClient, machine_id: str) -> Any:
    return _push_empty(SimpleNamespace(http=http), machine_id)  # type: ignore[arg-type]


def _push_empty_ok(http: TestClient, machine_id: str) -> bool:
    response = _push(http, machine_id)
    assert response.status_code == 200, response.text
    return True


@pytest.mark.parametrize("path", ["/billing/checkout", "/billing/portal", "/billing/refresh"])
def test_the_openapi_503_names_every_code_the_route_can_raise(path: str) -> None:
    """Sol P1 on #6833: the 503 listed only the credential layer's code."""
    from fastapi import FastAPI  # a bare app: the contract lives on the router, not the hub

    app = FastAPI()
    app.include_router(service_billing.router)
    described = app.openapi()["paths"][path]["post"]["responses"]["503"]["description"]
    for code in (
        "SYNC_ENFORCE_NOT_ACTIVE",
        entitlement_gate.NOT_ENFORCED_CODE,
        entitlement_gate.MULTI_OWNER_CODE,
        entitlement_gate.PROVIDER_CODE,
    ):
        assert code in described
