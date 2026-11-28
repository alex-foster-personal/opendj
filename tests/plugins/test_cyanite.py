"""INTEL-13640: official Cyanite REST wrapper, claim envelope, and rate headers.

[if] Cyanite plugin acceptance rules apply [then] fixture tests enforce claims and quota, [else stop].
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.engine_core.plugins_api import StoreConfig, mount_plugins
from apps.plugins import cyanite
from apps.plugins.manifest import ManifestError, manifest_from_dict
from apps.plugins.providers import ProviderRegistry
from tests.plugins.plugin_kit import BASE, LocalStore, restore_apps_path  # noqa: F401

pytestmark = pytest.mark.requirement("INTEL-13640")

_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "cyanite"


def _client(tmp_path: Path) -> TestClient:
    app = FastAPI()
    mount_plugins(
        app, tmp_path, config=StoreConfig(fetch=LocalStore().fetch, base_url=BASE, trusted=LocalStore().trusted)
    )
    return TestClient(app)


def _cyanite_manifest() -> dict:
    return {
        "schema": 1,
        "id": "opendj.cyanite",
        "name": "Cyanite",
        "version": "0.1.0",
        "summary": "Optional Cyanite enrichment",
        "publisher": "Open DJ",
        "trust": "first-party",
        "kind": "module",
        "tier": 0,
        "channel": "stable",
        "license": "Apache-2.0",
        "permissions": ["net:internet"],
        "provider": {
            "capability_kind": "API",
            "credential_env": "CYANITE_API_KEY",
            "terms_url": "https://cyanite.ai/legal-notice/",
            "provenance_fields": ["provider", "model_version", "observed_at"],
        },
        "python": {
            "packages": ["plugtest_cyanite"],
            "register": "apps.plugtest_cyanite.plugin:register",
            "requires": [],
            "api_prefixes": ["/cyanite-mod"],
        },
        "files": {
            "python/apps/plugtest_cyanite/__init__.py": "0" * 64,
            "python/apps/plugtest_cyanite/plugin.py": "0" * 64,
        },
    }


@pytest.mark.requirement("INTEL-13640")
def test_missing_cyanite_credential_does_not_block_plugin_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] Cyanite has no credential [then] core plugin listing still responds, [else stop]."""
    monkeypatch.delenv(cyanite.CYANITE_API_KEY_ENV, raising=False)
    monkeypatch.delenv(cyanite.CYANITE_FIXTURE_ROOT_ENV, raising=False)
    client = _client(tmp_path)
    ready = client.get("/api/v1/plugins/cyanite/ready").json()
    assert ready["configured"] is False
    assert client.get("/api/v1/plugins").status_code == 200


@pytest.mark.requirement("INTEL-13640")
def test_recorded_endpoints_emit_complete_v2_claim_wire_with_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] fixtures replay Cyanite model and search endpoints [then] V2 claim wire and quota survive, [else stop]."""
    monkeypatch.setenv(cyanite.CYANITE_FIXTURE_ROOT_ENV, str(_FIXTURES))
    monkeypatch.delenv(cyanite.CYANITE_API_KEY_ENV, raising=False)
    registry = ProviderRegistry()
    client = cyanite.CyaniteClient.from_environ(registry=registry)
    claims, quota = cyanite.enrich_from_fixtures(
        client,
        stable_id="t-cyanite-demo",
        library_track_id="libtr_demo",
        input_fingerprint="fp-demo",
        observed_at="2026-11-12T20:00:00+00:00",
    )
    assert claims
    kinds = {c["kind"] for c in claims}
    assert "semantic_tag" in kinds
    assert "generated_description" in kinds
    for wire in claims:
        cyanite.assert_v2_wire_complete(wire)
        assert wire["source"]["provider"] == "cyanite"
    assert quota is not None
    assert quota.limit == 30
    assert quota.retry_after_s == 15
    recorded = registry.record_quota(cyanite.PLUGIN_ID, {"x-ratelimit-remaining": "27"})
    assert recorded.remaining == 27


@pytest.mark.requirement("INTEL-13640")
def test_generated_description_stays_a_claim_not_canonical_metadata() -> None:
    """[if] a description is mapped [then] it is a generated_description claim, [else stop]."""
    items = [
        {
            "version": "transformerCaption",
            "caption": "Warm pads under a crisp hi-hat pattern.",
        }
    ]
    claims = cyanite.claims_from_model_items(
        stable_id="t-desc",
        input_fingerprint="fp",
        items=items,
        observed_at="2026-11-12T20:00:00+00:00",
    )
    assert len(claims) == 1
    assert claims[0].kind == "generated_description"
    wire = cyanite.v2_wire(claims[0])
    assert wire["kind"] == "generated_description"
    claims[0].validate()


@pytest.mark.requirement("INTEL-13640")
def test_rate_limit_headers_are_not_dropped_from_quota_record() -> None:
    """[if] responses carry rate-limit headers [then] the quota record keeps them, [else stop]."""
    headers = {
        "X-RateLimit-Limit": "500",
        "X-RateLimit-Remaining": "12",
        "X-RateLimit-Reset": "1731341200",
        "Retry-After": "8",
    }
    quota = cyanite.record_response_quota(ProviderRegistry(), cyanite.PLUGIN_ID, headers)
    assert quota.limit == 500
    assert quota.remaining == 12
    assert quota.reset_at == 1731341200
    assert quota.retry_after_s == 8


@pytest.mark.requirement("INTEL-13640")
def test_forbidden_ci_paths_refuse_webapp_rotation_and_tiny_benchmarks() -> None:
    """[if] a test names a forbidden Cyanite path [then] the wrapper refuses it, [else stop]."""
    with pytest.raises(cyanite.CyaniteForbiddenPath):
        cyanite.refuse_forbidden_test_path("account-rotation/scrape")
    with pytest.raises(cyanite.CyaniteForbiddenPath):
        cyanite.refuse_forbidden_test_path("five-track-similarity-benchmark")
    assert cyanite.SIMILARITY_CATALOG_MIN_TRACKS >= 1000
    assert cyanite.FREE_WEB_MONTHLY_ANALYSES == 5


@pytest.mark.requirement("INTEL-13640")
def test_opendj_cyanite_manifest_requires_provenance_and_api_key_env() -> None:
    """[if] opendj.cyanite manifest omits provenance [then] parsing refuses it, [else stop]."""
    raw = _cyanite_manifest()
    assert manifest_from_dict(raw).provider is not None
    raw["provider"]["provenance_fields"] = ["provider"]
    with pytest.raises(ManifestError, match="provenance_fields"):
        manifest_from_dict(raw)


@pytest.mark.requirement("INTEL-13640")
def test_http_enrich_route_uses_fixtures_without_live_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] POST /plugins/cyanite/enrich runs on fixtures [then] it returns claim JSON, [else stop]."""
    monkeypatch.setenv(cyanite.CYANITE_FIXTURE_ROOT_ENV, str(_FIXTURES))
    monkeypatch.delenv(cyanite.CYANITE_API_KEY_ENV, raising=False)
    client = _client(tmp_path)
    out = client.post(
        "/api/v1/plugins/cyanite/enrich",
        json={
            "stable_id": "t-cyanite-demo",
            "library_track_id": "libtr_demo",
            "input_fingerprint": "fp-demo",
            "observed_at": "2026-11-12T20:00:00+00:00",
        },
    )
    assert out.status_code == 200, out.text
    body = out.json()
    assert body["claims"]
    assert body["quota"]["retry_after_s"] == 15


@pytest.mark.requirement("INTEL-13640")
def test_facts_route_documents_public_limits_without_credentials(tmp_path: Path) -> None:
    """[if] GET /plugins/cyanite/facts runs [then] published limits are on the wire, [else stop]."""
    client = _client(tmp_path)
    facts = client.get("/api/v1/plugins/cyanite/facts").json()
    assert facts["free_web_monthly_analyses"] == 5
    assert facts["api_base_fee_eur_month"] == 290
    assert "x-ratelimit-limit" in facts["rate_limit_headers"]
