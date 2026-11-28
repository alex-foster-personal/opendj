"""Regression: operational health and readiness wire must not leak secrets (issue #12953)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.webui.server.models import HealthOut
from apps.webui.server.routes.health import (
    assert_operational_wire_safe,
    bug_report_health_summary,
    health_wire_text,
)
from tests.test_schema_time_travel import _verified_v5_sql
from tests.webui.app_fixtures import client_fixture  # noqa: F401  (pytest fixture)
from tests.webui.test_preflight import _build_client

_CANARY_ENV_NAME = "HEALTH_REDACT_BENIGN_CANARY"
# Deliberately not ghp_/sk- shaped: gitleaks flags those literals in tracked files.
_TOKEN_CANARY_VALUE = "health-redact-token-canary-12953-wire"
_SECRET_CANARY_VALUE = "health-redact-secret-canary-12953"


def _plant_token_shaped_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HEALTH_REDACT_GITHUB_TOKEN", _TOKEN_CANARY_VALUE)
    monkeypatch.setenv("HEALTH_REDACT_CLIENT_SECRET", _SECRET_CANARY_VALUE)
    monkeypatch.setenv(_CANARY_ENV_NAME, "irrelevant-value")


@pytest.fixture
def unmigrated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    state_path = tmp_path / "state.db"
    conn = sqlite3.connect(str(state_path))
    try:
        conn.executescript(_verified_v5_sql())
        conn.execute(
            "INSERT INTO tracks(stable_id, stable_id_tier, title, "
            "  file_path, created_at, updated_at) "
            "VALUES ('sid-v5', 'inferred', 'Old Build Track', "
            "  '/music/old.mp3', ?, ?)",
            (
                datetime.now(UTC).isoformat(),
                datetime.now(UTC).isoformat(),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    with _build_client(monkeypatch, state_path) as client:
        yield client


@pytest.mark.requirement("PLATFORM-14434")
def test_process_env_token_values_never_reach_health_wire(client, monkeypatch):
    """[if] process environment includes token-shaped values [then] health wire omits them, [else stop]."""
    _plant_token_shaped_env(monkeypatch)
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    assert_operational_wire_safe(
        resp.text,
        benign_env_names=(_CANARY_ENV_NAME,),
    )


@pytest.mark.requirement("PLATFORM-14434")
def test_health_serialization_paths_omit_secrets(client, monkeypatch):
    """[if] health serializes its response [then] wire JSON omits token-shaped env values, [else stop]."""
    _plant_token_shaped_env(monkeypatch)
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    health = HealthOut.model_validate(resp.json())
    for wire in (
        health_wire_text(health),
        json.dumps(bug_report_health_summary(health)),
    ):
        assert_operational_wire_safe(
            wire,
            benign_env_names=(_CANARY_ENV_NAME,),
        )


@pytest.mark.requirement("PLATFORM-14434")
def test_preflight_fail_readiness_wire_omits_secrets(unmigrated_client, monkeypatch):
    """[if] readiness returns a failing result [then] wire JSON omits secrets, [else stop]."""
    _plant_token_shaped_env(monkeypatch)
    resp = unmigrated_client.get("/api/v1/preflight")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "fail"
    assert_operational_wire_safe(
        resp.text,
        benign_env_names=(_CANARY_ENV_NAME,),
    )
