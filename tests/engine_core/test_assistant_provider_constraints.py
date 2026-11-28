"""PLUG-13651: assistant catalog constraints for intelligence providers (#11256).

[if] a catalog hit breaks provider or owned-library labeling [then] it is refused, [else stop].
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.api import router as assistant_router
from apps.engine_core.assistant.core_tools import (
    ASSISTANT_PROVIDER_FIXTURE_TRANSCRIPTS,
    label_catalog_constrained_hit,
    transcript_labels_catalog_hit,
)
from apps.plugins.providers import ProviderError, require_parent_allowed_use_review

pytestmark = pytest.mark.requirement("PLUG-13651")

_HIT = {
    "provider": "epidemic-sound",
    "provider_label": "Epidemic Sound",
    "catalog_constraint": "partner API catalog",
    "title": "Midnight Drive",
    "in_owned_library": False,
}


def test_production_library_hit_cannot_be_labeled_as_owned() -> None:
    """[if] a production-library hit is marked owned [then] labeling refuses, [else stop]."""
    bad = {**_HIT, "in_owned_library": True}
    with pytest.raises(ToolFailure, match="owned library"):
        label_catalog_constrained_hit(bad)


def test_provider_hits_must_name_provider_and_catalog_constraint() -> None:
    """[if] provider or catalog constraint is missing [then] labeling refuses, [else stop]."""
    with pytest.raises(ToolFailure, match="catalog constraint"):
        label_catalog_constrained_hit({**_HIT, "catalog_constraint": "  "})
    with pytest.raises(ToolFailure, match="already owned"):
        transcript_labels_catalog_hit(
            "Epidemic Sound catalog (partner API catalog): Midnight Drive is in your owned library",
            provider="epidemic-sound",
            catalog_constraint="partner API catalog",
            provider_label="Epidemic Sound",
        )


@pytest.mark.parametrize("row", ASSISTANT_PROVIDER_FIXTURE_TRANSCRIPTS)
def test_fixture_transcripts_label_catalog_constrained_hits(row: dict[str, str]) -> None:
    """[if] assistant fixture transcripts ship [then] each names provider and catalog constraint, [else stop]."""
    transcript_labels_catalog_hit(
        row["transcript"],
        provider=row["provider"],
        catalog_constraint=row["catalog_constraint"],
        provider_label=row.get("provider_label"),
    )


def test_artlist_and_musicbed_stay_off_without_parent_review() -> None:
    """[if] Artlist or Musicbed lacks parent allowed-use review [then] enable is refused, [else stop]."""
    for plugin_id in ("opendj.artlist", "opendj.musicbed"):
        with pytest.raises(ProviderError, match="allowed-use review"):
            require_parent_allowed_use_review(plugin_id, allowed_use_reviewed=False)
    require_parent_allowed_use_review("opendj.artlist", allowed_use_reviewed=True)


def test_provider_policy_and_label_endpoints() -> None:
    """[if] the sidebar loads provider policy [then] fixtures and labels round-trip on HTTP, [else stop]."""
    app = FastAPI()
    app.include_router(assistant_router, prefix="/api/v1")
    client = TestClient(app)
    policy = client.get("/api/v1/assistant/provider-policy")
    assert policy.status_code == 200
    body = policy.json()
    assert body["fixture_transcripts"]
    assert "opendj.artlist" in body["parent_review_required"]
    labeled = client.post("/api/v1/assistant/label-provider-hit", json=_HIT)
    assert labeled.status_code == 200
    out = labeled.json()
    assert "not in your owned library" in out["assistant_label"]
    assert out["in_owned_library"] is False
