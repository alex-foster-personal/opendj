"""INTEL-13645: Epidemic Sound official partner API and MCP wrapper.

[if] Epidemic Sound acceptance rules apply [then] fixture tests enforce claims and listing gates, [else stop].
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.engine_core.plugins_api import StoreConfig, mount_plugins
from apps.plugins import epidemic_sound
from apps.plugins.listing import ListingError, listing_from_dict
from apps.plugins.manifest import ManifestError, manifest_from_dict
from apps.plugins.providers import ProviderError, ProviderRegistry
from tests.plugins.plugin_kit import BASE, LocalStore, listing_for, restore_apps_path  # noqa: F401

pytestmark = pytest.mark.requirement("INTEL-13645")

_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "epidemic"


def _client(tmp_path: Path) -> TestClient:
    app = FastAPI()
    mount_plugins(
        app, tmp_path, config=StoreConfig(fetch=LocalStore().fetch, base_url=BASE, trusted=LocalStore().trusted)
    )
    return TestClient(app)


def _epidemic_manifest() -> dict:
    return {
        "schema": 1,
        "id": epidemic_sound.PLUGIN_ID,
        "name": "Epidemic Sound",
        "version": "0.1.0",
        "summary": "Optional Epidemic Sound discovery",
        "publisher": "Open DJ",
        "trust": "first-party",
        "kind": "module",
        "tier": 0,
        "channel": "stable",
        "license": "Apache-2.0",
        "permissions": ["net:internet"],
        "provider": {
            "capability_kind": "API",
            "credential_env": epidemic_sound.EPIDEMIC_API_KEY_ENV,
            "terms_url": epidemic_sound.OFFICIAL_DOCS_URL,
            "provenance_fields": list(epidemic_sound.EPIDEMIC_PROVENANCE_FIELDS),
        },
        "python": {
            "packages": ["plugtest_epidemic"],
            "register": "apps.plugtest_epidemic.plugin:register",
            "requires": [],
            "api_prefixes": ["/epidemic-mod"],
        },
        "files": {
            "python/apps/plugtest_epidemic/__init__.py": "0" * 64,
            "python/apps/plugtest_epidemic/plugin.py": "0" * 64,
        },
    }


def _epidemic_listing(plugin_id: str) -> dict:
    listing, _ = listing_for(plugin_id, capability_kind="API")
    listing["provider_owner"] = "Epidemic Sound AB"
    listing["official_docs_url"] = epidemic_sound.OFFICIAL_DOCS_URL
    listing["allowed_use_review"] = "Partner API and MCP only; catalog previews stay outside the owned library."
    return listing


@pytest.mark.requirement("INTEL-13645")
def test_disallowed_epidemic_url_is_refused() -> None:
    """[if] the wrapper targets a non-official Epidemic URL [then] it refuses the call, [else stop]."""
    with pytest.raises(epidemic_sound.EpidemicForbiddenUrl):
        epidemic_sound.assert_allowed_epidemic_url("https://www.epidemicsound.com/tools/discover/")
    epidemic_sound.assert_allowed_epidemic_url("https://api.epidemicsound.com/v0/tracks/search")


@pytest.mark.requirement("INTEL-13645")
def test_catalog_hits_carry_claim_envelope_and_catalog_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] highlight, version, or loop results are stored [then] they carry claim envelope and catalog id, [else stop]."""
    monkeypatch.setenv(epidemic_sound.EPIDEMIC_FIXTURE_ROOT_ENV, str(_FIXTURES))
    monkeypatch.delenv(epidemic_sound.EPIDEMIC_API_KEY_ENV, raising=False)
    client = epidemic_sound.EpidemicClient.from_environ(registry=ProviderRegistry())
    claims, _ = epidemic_sound.enrich_from_fixtures(
        client,
        stable_id="t-es-demo",
        reference_track_id="es-ref-demo",
        input_fingerprint="fp-es",
        observed_at="2026-11-12T20:00:00+00:00",
    )
    dimensions = {c["concept"] for c in claims}
    assert {"semantic_search", "similarity", "highlight", "loop", "version"} <= dimensions
    for wire in claims:
        epidemic_sound.assert_catalog_claim_wire_complete(wire)
        assert wire["catalog_identity"]["owned_library"] is False


@pytest.mark.requirement("INTEL-13645")
def test_epidemic_credentials_are_redacted_from_logs_and_metadata() -> None:
    """[if] Epidemic credentials would enter logs or library metadata [then] they are redacted or refused, [else stop]."""
    secret = "es-mcp-fixture-token-9b1c"
    client = epidemic_sound.EpidemicClient.from_environ({"EPIDEMIC_SOUND_MCP_API_KEY": secret})
    records: list[logging.LogRecord] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    log = logging.getLogger("tests.plugins.epidemic.redact")
    log.handlers.clear()
    handler = _Capture()
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    epidemic_sound.safe_provider_log(log, logging.INFO, f"bearer={secret}", client)
    assert records
    assert secret not in records[0].getMessage()
    with pytest.raises(ProviderError, match="secret"):
        epidemic_sound.refuse_credentials_in_metadata({"note": secret}, client)


@pytest.mark.requirement("INTEL-13645")
def test_unconfigured_epidemic_does_not_block_core_plugin_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] Epidemic is disabled [then] core plugin listing and search still respond, [else stop]."""
    monkeypatch.delenv(epidemic_sound.EPIDEMIC_API_KEY_ENV, raising=False)
    monkeypatch.delenv(epidemic_sound.EPIDEMIC_MCP_KEY_ENV, raising=False)
    monkeypatch.delenv(epidemic_sound.EPIDEMIC_FIXTURE_ROOT_ENV, raising=False)
    client = _client(tmp_path)
    ready = client.get("/api/v1/plugins/epidemic-sound/ready").json()
    assert ready["configured"] is False
    assert client.get("/api/v1/plugins").status_code == 200


@pytest.mark.requirement("INTEL-13645")
def test_stable_api_listing_without_owner_docs_or_allowed_use_review_is_refused() -> None:
    """[if] a listing omits owner, docs URL, or allowed-use review [then] parsing refuses it, [else stop]."""
    raw = _epidemic_listing(epidemic_sound.PLUGIN_ID)
    listing_from_dict(raw, epidemic_sound.PLUGIN_ID)
    raw.pop("provider_owner")
    with pytest.raises(ListingError, match="provider_owner"):
        listing_from_dict(raw, epidemic_sound.PLUGIN_ID)


@pytest.mark.requirement("INTEL-13645")
def test_opendj_epidemic_manifest_requires_official_provenance() -> None:
    """[if] opendj.epidemic-sound manifest omits provenance [then] parsing refuses it, [else stop]."""
    raw = _epidemic_manifest()
    assert manifest_from_dict(raw).provider is not None
    raw["provider"]["provenance_fields"] = ["provider"]
    with pytest.raises(ManifestError, match="provenance_fields"):
        manifest_from_dict(raw)


@pytest.mark.requirement("INTEL-13645")
def test_http_enrich_route_round_trips_fixture_claims_without_live_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] POST /plugins/epidemic-sound/enrich runs on fixtures [then] it returns catalog claim JSON, [else stop]."""
    monkeypatch.setenv(epidemic_sound.EPIDEMIC_FIXTURE_ROOT_ENV, str(_FIXTURES))
    monkeypatch.delenv(epidemic_sound.EPIDEMIC_API_KEY_ENV, raising=False)
    client = _client(tmp_path)
    out = client.post(
        "/api/v1/plugins/epidemic-sound/enrich",
        json={
            "stable_id": "t-es-demo",
            "reference_track_id": "es-ref-demo",
            "input_fingerprint": "fp-es",
            "observed_at": "2026-11-12T20:00:00+00:00",
        },
    )
    assert out.status_code == 200, out.text
    body = out.json()
    assert body["claims"]
    assert body["quota"]["retry_after_s"] == 5
