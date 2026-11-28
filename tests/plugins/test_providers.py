"""PLUG-12089: music-intelligence provider capability kinds, credentials, quotas.

[if] a provider plugin breaks a capability, credential, quota or core rule [then] it is refused, [else stop].
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.engine_core.plugins_api import StoreConfig, mount_plugins
from apps.plugins.manifest import ManifestError, manifest_from_dict
from apps.plugins.providers import (
    ProviderError,
    ProviderRegistry,
    quota_from_headers,
    redact_secrets,
    refuse_secret_in_metadata,
    safe_log_line,
    store_surface,
)
from tests.plugins.plugin_kit import BASE, LocalStore, provider_plugin, restore_apps_path  # noqa: F401

pytestmark = pytest.mark.requirement("PLUG-12089")


def _boot(data: Path, store: LocalStore) -> TestClient:
    app = FastAPI()
    mount_plugins(app, data, config=StoreConfig(fetch=store.fetch, base_url=BASE, trusted=store.trusted))
    return TestClient(app)


def test_a_provider_manifest_without_capability_kind_is_refused() -> None:
    """[if] a provider plugin omits capability_kind [then] parsing refuses it, [else stop]."""
    raw = provider_plugin().manifest
    del raw["provider"]["capability_kind"]
    with pytest.raises(ManifestError, match="capability_kind"):
        manifest_from_dict(raw)
    assert manifest_from_dict(provider_plugin().manifest).provider is not None  # control


@pytest.mark.parametrize("kind", ["REST", "scrape", ""])
def test_a_provider_manifest_with_an_unknown_capability_kind_is_refused(kind: str) -> None:
    """[if] a provider uses a value other than the allowed kinds [then] parsing refuses it, [else stop]."""
    raw = provider_plugin().manifest
    raw["provider"]["capability_kind"] = kind
    with pytest.raises(ManifestError, match="capability_kind"):
        manifest_from_dict(raw)


def test_a_provider_secret_is_redacted_from_logs_and_refused_in_track_metadata() -> None:
    """[if] a provider secret would enter a log line or track field [then] it is redacted or refused, [else stop]."""
    secret = "live-vendor-token-7f2a"
    assert secret not in redact_secrets(f"configured key {secret}", (secret,))
    records: list[logging.LogRecord] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    log = logging.getLogger("tests.plugins.providers.redact")
    log.handlers.clear()
    handler = _Capture()
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    safe_log_line(log, logging.INFO, f"token={secret}", secret)
    assert records
    assert secret not in records[0].getMessage()
    with pytest.raises(ProviderError, match="secret"):
        refuse_secret_in_metadata({"cue": secret}, (secret,))


def test_quota_from_headers_keeps_every_rate_limit_field() -> None:
    """[if] a provider response carries rate-limit headers [then] the quota record keeps them, [else stop]."""
    quota = quota_from_headers(
        {
            "X-RateLimit-Limit": "120",
            "X-RateLimit-Remaining": "15",
            "X-RateLimit-Reset": "1700000000",
            "Retry-After": "30",
        }
    )
    assert quota.limit == 120
    assert quota.remaining == 15
    assert quota.reset_at == 1700000000
    assert quota.retry_after_s == 30
    registry = ProviderRegistry()
    recorded = registry.record_quota("opendj.test-provider", {"x-ratelimit-limit": "5"})
    assert recorded.limit == 5


@pytest.mark.parametrize("kind", ["trial", "unavailable"])
def test_trial_and_unavailable_listings_are_not_stable_api(kind: str) -> None:
    """[if] a listing is for trial or unavailable [then] it is not shown as stable API, [else stop]."""
    assert store_surface(kind) != "stable-api"
    built = provider_plugin(capability_kind=kind)
    assert built.listing["capability_kind"] == kind
    assert store_surface(built.manifest["provider"]["capability_kind"]) == kind


def test_get_plugins_reports_provider_surface_for_a_fixture_provider(tmp_path: Path) -> None:
    """[if] GET /api/v1/plugins runs [then] it reports capability, quota fields and load status, [else stop]."""
    plugin = provider_plugin()
    store = LocalStore()
    store.publish("stable", [plugin])
    client = _boot(tmp_path, store)
    row = next(
        r
        for r in client.get("/api/v1/plugins", params={"refresh": True}).json()["plugins"]
        if r["plugin_id"] == plugin.manifest["id"]
    )
    provider = row["provider"]
    assert provider["capability_kind"] == "API"
    assert provider["store_surface"] == "stable-api"
    assert provider["provenance_fields"] == ["provider", "model_version", "observed_at"]
    assert provider["credential_env"] == "OPENDJ_TEST_PROVIDER_KEY"
    assert row["load_status"] is None
    assert row["listing"]["store_surface"] == "stable-api"
