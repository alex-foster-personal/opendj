"""Health exposes only the cached, immutable build revision."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from apps.engine_core.build_info import (
    MANIFEST_ENV,
    BuildIdentity,
    BuildInfoOut,
    add_build_info_route,
)
from apps.shared.app_version import APP_VERSION
from apps.webui.server.models import HealthOut
from apps.webui.server.routes.health import (
    assert_operational_wire_safe,
    health_wire_text,
)
from tests.webui.app_fixtures import client_fixture  # noqa: F401  (pytest fixture)

_PACKAGED_SHA = "a" * 40
_REPLACEMENT_SHA = "b" * 40
_PRIVATE_MANIFEST_VALUE = "private-manifest-value-must-not-leak"


def _add_build_info_before_spa(client: TestClient, manifest: Path) -> None:
    """Mount the real build-info route before the webui's catch-all SPA mount."""
    add_build_info_route(
        client.app,
        environ={MANIFEST_ENV: str(manifest)},
        repo_root=manifest.parent,
    )
    route = next(
        route
        for route in client.app.router.routes
        if isinstance(route, APIRoute) and route.path == "/api/v1/build-info"
    )
    client.app.router.routes.remove(route)
    client.app.router.routes.insert(0, route)


def _write_manifest(path: Path, sha: str) -> None:
    """Write synthetic disposable payload input for the real resolver."""
    path.write_text(
        json.dumps(
            {
                "schema": 1,
                "kind": "opendj-engine-payload",
                "private": _PRIVATE_MANIFEST_VALUE,
                "identity": {
                    "app_version": APP_VERSION,
                    "built_at_utc": "2026-11-19T00:00:00Z",
                    "bundle_identifier": "com.opendj.test",
                    "engine_version": APP_VERSION,
                    "git_branch": "test-branch",
                    "git_dirty": False,
                    "git_sha": sha[:8],
                    "git_sha_full": sha,
                    "lane_label": "test",
                    "product_name": "Open DJ test payload",
                },
            }
        ),
        encoding="utf-8",
    )


def _resolved_identity(sha: str) -> BuildIdentity:
    """Construct real dependency data; the health route still does the projection."""
    return BuildIdentity(
        info=BuildInfoOut(
            source="repo",
            engine_version=APP_VERSION,
            git_sha=sha[:8],
            git_sha_full=sha,
            git_branch="test-branch",
            git_dirty=False,
            built_at_utc="2026-11-19T00:00:00Z",
            built_at_kind="engine-start",
        ),
        failure=None,
    )


@pytest.mark.requirement("PLATFORM-16406")
def test_packaged_health_revision_is_exact_and_immutable(client: TestClient, tmp_path: Path) -> None:
    """[if] a packaged build resolves a revision [then] health keeps its exact cached SHA, [else stop]."""
    manifest = tmp_path / "manifest.json"
    _write_manifest(manifest, _PACKAGED_SHA)
    _add_build_info_before_spa(client, manifest)

    first = client.get("/api/v1/health")
    assert first.status_code == 200
    assert first.json()["version"] == APP_VERSION
    assert first.json()["git_sha_full"] == _PACKAGED_SHA
    assert _PRIVATE_MANIFEST_VALUE not in first.text
    assert str(manifest) not in first.text

    _write_manifest(manifest, _REPLACEMENT_SHA)
    second = client.get("/api/v1/health")
    second_build_info = client.get("/api/v1/build-info")
    assert second.status_code == 200
    assert second.json()["git_sha_full"] == _PACKAGED_SHA
    assert second_build_info.status_code == 200
    assert second_build_info.json()["git_sha_full"] == _PACKAGED_SHA


@pytest.mark.requirement("PLATFORM-16406")
def test_health_returns_null_when_identity_is_absent_or_failed(client: TestClient, tmp_path: Path) -> None:
    """[if] identity is absent or failed [then] health returns a null SHA without diagnostics, [else stop]."""
    absent = client.get("/api/v1/health")
    assert absent.status_code == 200
    assert absent.json()["git_sha_full"] is None

    missing = tmp_path / "missing-manifest.json"
    _add_build_info_before_spa(client, missing)
    failed = client.get("/api/v1/health")
    failed_build_info = client.get("/api/v1/build-info")
    assert failed.status_code == 200
    assert failed.json()["git_sha_full"] is None
    assert str(missing) not in failed.text
    assert "build identity" not in failed.text
    assert failed_build_info.status_code == 503
    assert failed_build_info.json()["error"] == "build_identity_unavailable"


@pytest.mark.requirement("PLATFORM-16406")
def test_health_serializes_only_the_cached_revision(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] health output is serialized [then] revision and null types remain safe, [else stop]."""
    client.app.state.build_identity = _resolved_identity(_PACKAGED_SHA)
    monkeypatch.setenv("HEALTH_BUILD_IDENTITY_SECRET", "health-build-secret-canary")
    response = client.get("/api/v1/health")
    assert response.status_code == 200

    health = HealthOut.model_validate(response.json())
    wire = health_wire_text(health)
    assert json.loads(wire)["git_sha_full"] == _PACKAGED_SHA
    assert_operational_wire_safe(
        wire,
        environ={"HEALTH_BUILD_IDENTITY_SECRET": "health-build-secret-canary"},
        benign_env_names=("HEALTH_BUILD_IDENTITY_SECRET",),
    )

    client.app.state.build_identity = None
    null_health = HealthOut.model_validate(client.get("/api/v1/health").json())
    null_wire = health_wire_text(null_health)
    assert json.loads(null_wire)["git_sha_full"] is None
    assert_operational_wire_safe(
        null_wire,
        environ={"HEALTH_BUILD_IDENTITY_SECRET": "health-build-secret-canary"},
        benign_env_names=("HEALTH_BUILD_IDENTITY_SECRET",),
    )

    schema = client.get("/openapi.json").json()["components"]["schemas"]["HealthOut"]
    revision_schema = schema["properties"]["git_sha_full"]
    assert HealthOut.model_fields["git_sha_full"].default is None
    assert revision_schema.get("default") is None
    assert {entry["type"] for entry in revision_schema["anyOf"]} == {"string", "null"}
    assert schema["properties"]["version"]["type"] == "string"
