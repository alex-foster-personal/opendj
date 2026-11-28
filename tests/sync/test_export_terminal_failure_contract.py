"""[if] an export fails [then] its typed recovery state is observable, [else stop]."""

from __future__ import annotations

import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.feature_flags import load_flags
from apps.shared.rekordbox_writeback import REKORDBOX_WRITEBACK_ENABLED_ENV
from apps.sync.usb.health import (
    ExportJobResult,
    classify_usb_export_failure,
    export_job_begin,
    export_job_fail,
    export_job_reset_for_tests,
    export_job_snapshot,
    export_job_succeed,
)
from apps.sync.usb.pioneer import export_workflow as workflow
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend
from apps.webui.server.routes.usb_volume_lock import volume_operation

pytestmark = [pytest.mark.requirement("CAT-06"), pytest.mark.rekordbox_writeback]


@pytest.fixture(autouse=True)
def _reset_export_job_state() -> None:
    export_job_reset_for_tests()
    yield
    export_job_reset_for_tests()


def _client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.delenv("MDT_BUILD_PROFILE", raising=False)
    monkeypatch.delenv("MDT_FEATURE_FLAGS_FILE", raising=False)
    monkeypatch.setenv(REKORDBOX_WRITEBACK_ENABLED_ENV, "1")
    app = create_app(
        backend=InMemoryBackend(),
        mount_frontend=False,
        enable_cors=False,
        client_error_log_dir=tmp_path,
        feature_flags=load_flags(tmp_path / "data"),
    )
    return TestClient(app)


def _apply_payload(tmp_path: Path, *, plan_id: str = "plan-test") -> dict[str, object]:
    """Synthesized request data for a disposable contract test only."""
    return {
        "plan": {
            "plan_id": plan_id,
            "schema_version": 999,
            "scope": "onelibrary_overlay_only",
            "template_path": str(tmp_path / "template.db"),
            "template_sha256": "0" * 64,
            "target_root": str(tmp_path / "target"),
            "volume_label": "TEST-USB",
            "volume_uuid": "test-uuid",
            "authorization_id": "test-auth",
            "output_relative_path": "PIONEER/rekordbox/exportLibrary.db",
            "playlists": [],
            "track_updates": [],
        },
        "confirmation": plan_id,
    }


def test_apply_failure_is_readable_as_terminal_typed_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _client(tmp_path, monkeypatch) as client:
        response = client.post("/api/v1/usb-export/apply", json=_apply_payload(tmp_path))
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "plan_schema_invalid"

        status = client.get("/api/v1/errors/export-job")

    assert status.status_code == 200
    body = status.json()
    assert body["job_id"] == "plan-test"
    assert body["phase"] == "failed"
    assert body["failure"]["code"] == "plan_schema_invalid"
    assert body["failure"]["message"] == "unsupported plan schema/scope: 999/onelibrary_overlay_only"
    assert body["failure"]["retryable"] is False
    assert body["failure"]["terminal"] is True
    assert math.isfinite(body["updated_at"])


def test_volume_busy_is_readable_as_retryable_typed_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = _apply_payload(tmp_path, plan_id="plan-busy")
    target = Path(payload["plan"]["target_root"])
    with _client(tmp_path, monkeypatch) as client, volume_operation(target):
        response = client.post("/api/v1/usb-export/apply", json=payload)
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "usb_volume_busy"
        status = client.get("/api/v1/errors/export-job")

    assert status.status_code == 200
    body = status.json()
    assert body["job_id"] == "plan-busy"
    assert body["phase"] == "failed"
    assert body["failure"]["message"] == response.json()["detail"]["message"]
    assert body["failure"]["retryable"] is True
    assert body["failure"]["terminal"] is False


def test_production_app_exposes_typed_export_job_endpoint() -> None:
    paths = create_app(mount_frontend=False).openapi()

    assert "/api/v1/errors/export-job" in paths["paths"]
    schemas = paths["components"]["schemas"]
    assert "ExportJobStatusOut" in schemas
    assert "ExportJobFailureOut" in schemas
    assert schemas["ExportJobStatusOut"]["properties"]["phase"]["enum"] == [
        "idle",
        "running",
        "succeeded",
        "failed",
    ]


def test_export_job_lifecycle_clears_failure_on_new_attempt_and_success() -> None:
    assert export_job_snapshot() == ExportJobResult(None, "idle", None, None)
    token = export_job_begin("plan-one")
    assert export_job_snapshot().phase == "running"
    export_job_fail(token, "plan_schema_invalid", "bad schema")
    assert export_job_snapshot().failure is not None

    next_token = export_job_begin("plan-two")
    assert export_job_snapshot().failure is None
    export_job_succeed(next_token)
    assert export_job_snapshot().phase == "succeeded"
    assert export_job_snapshot().failure is None


@pytest.mark.parametrize(
    ("code", "retryable"),
    [
        (code, True)
        for code in (
            "usb_volume_busy",
            "template_changed",
            "target_changed",
            "target_identity_changed",
            "target_probe_failed",
            "promotion_failed",
        )
    ]
    + [
        ("plan_schema_invalid", False),
        ("readback_failed", False),
        ("rollback_refused", False),
        ("future_code", False),
    ],
)
def test_failure_classifier_is_exclusive_and_preserves_details(code: str, retryable: bool) -> None:
    failure = classify_usb_export_failure(code, "original message")

    assert failure.code == code
    assert failure.message == "original message"
    assert failure.retryable is retryable
    assert failure.terminal is (not retryable)


def test_stale_completion_cannot_replace_newer_attempt() -> None:
    older = export_job_begin("same-plan")
    newer = export_job_begin("same-plan")

    export_job_succeed(older)
    assert export_job_snapshot().phase == "running"
    export_job_fail(older, "promotion_failed", "old failure")
    assert export_job_snapshot().phase == "running"

    export_job_succeed(newer)
    assert export_job_snapshot().phase == "succeeded"


def test_unexpected_apply_exception_is_recorded_before_reraise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Dependency-isolation coverage for recording an unexpected apply failure."""

    def _boom(_payload: object) -> workflow.ExportPlan:
        raise RuntimeError("dependency exploded")

    monkeypatch.setattr(workflow.ExportPlan, "from_dict", staticmethod(_boom))
    with _client(tmp_path, monkeypatch) as client, pytest.raises(RuntimeError, match="dependency exploded"):
        client.post(
            "/api/v1/usb-export/apply",
            json=_apply_payload(tmp_path, plan_id="plan-unexpected"),
        )

    result = export_job_snapshot()
    assert result.job_id == "plan-unexpected"
    assert result.phase == "failed"
    assert result.failure is not None
    assert result.failure.code == "usb_export_unexpected_failure"
    assert result.failure.retryable is False
    assert result.failure.terminal is True
