"""Shared hub R2 client helper: real 503 path and per-router error-code wiring (#15094)."""

from __future__ import annotations

from functools import partial
from types import ModuleType

import pytest
from fastapi import HTTPException

from apps.cloud.config import CloudConfig, MissingEnvError
from apps.cloud.hub_lyrics_pair_client import LYRICS_PAIR_PRESIGN_FAILED
from apps.cloud.lyrics_asr_source import LYRICS_ASR_PRESIGN_FAILED
from apps.cloud.stem_source import STEM_BUNDLE_PRESIGN_FAILED
from apps.sync_hub import (
    service_lyrics_asr_assets,
    service_lyrics_pair_assets,
    service_request,
    service_stem_assets,
)


def test_hub_r2_clients_missing_env_answers_503_with_given_code(monkeypatch: pytest.MonkeyPatch) -> None:
    def _missing() -> CloudConfig:
        raise MissingEnvError("CF_R2_ACCOUNT_ID")

    monkeypatch.setattr(service_request.CloudConfig, "from_env", staticmethod(_missing))
    with pytest.raises(HTTPException) as caught:
        service_request.hub_r2_clients("X_CODE")
    assert caught.value.status_code == 503, "if missing R2 config does not answer 503 then broken"
    detail = caught.value.detail
    assert isinstance(detail, dict)
    assert detail["code"] == "X_CODE", "if the 503 does not carry the caller's code then broken"
    assert detail["message"].startswith("hub has no R2 credentials configured:"), (
        "if the 503 message text changed then broken"
    )
    assert "CF_R2_ACCOUNT_ID" in detail["message"]


@pytest.mark.parametrize(
    ("module", "code"),
    [
        (service_lyrics_asr_assets, LYRICS_ASR_PRESIGN_FAILED),
        (service_lyrics_pair_assets, LYRICS_PAIR_PRESIGN_FAILED),
        (service_stem_assets, STEM_BUNDLE_PRESIGN_FAILED),
    ],
)
def test_each_router_binds_shared_helper_to_its_own_code(module: ModuleType, code: str) -> None:
    bound = module._hub_r2_clients
    assert isinstance(bound, partial), "if a router keeps its own _hub_r2_clients body then broken"
    assert bound.func is service_request.hub_r2_clients
    assert bound.args == (code,), "if a router answers 503 with another router's code then broken"
