"""HTTP error mapping for ratings safety refusals on the rb-djay sync apply route (issue #12974).

[if] a ratings apply request hits a safety refusal [then] a typed status and stable code, never an unhandled server error, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.sync import apply_ratings, safety
from apps.webui.server.routes import rb_djay_sync

pytestmark = pytest.mark.requirement("PLATFORM-12974")

_RATINGS_URL = "/api/v1/rb-djay-sync/ratings/apply"


@pytest.fixture
def client() -> TestClient:
    """Mount only the rb-djay sync router so failures surface as raw server errors."""
    app = FastAPI()
    app.include_router(rb_djay_sync.router, prefix="/api/v1")
    return TestClient(app)


def _empty_diff(tmp_path: Path) -> Path:
    """Write a header-only ratings diff CSV with no target rows."""
    csv_path = tmp_path / "ratings-diff.csv"
    csv_path.write_text("rb_content_id,djay_uuid,resolution\n", encoding="utf-8")
    return csv_path


def test_live_ratings_apply_while_rekordbox_running_returns_409_safety_abort(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rekordbox running during a live ratings apply maps to 409 SAFETY_ABORT.

    [if] the process rail reports Rekordbox running for a live ratings request [then] 409 with code SAFETY_ABORT and the rail message, [else stop].
    """
    monkeypatch.setenv("MDT_REKORDBOX_WRITEBACK_ENABLED", "1")
    monkeypatch.setattr(safety, "_is_running", lambda name: name == "Rekordbox")

    def _live_run(rows: list[dict], **kwargs: object) -> int:
        """Stand in for the writer by hitting the real Rekordbox process rail."""
        safety.assert_target_not_running("rekordbox")
        return 0

    monkeypatch.setattr(apply_ratings, "live_run", _live_run)
    resp = client.post(
        _RATINGS_URL,
        json={
            "dry_run": False,
            "live": True,
            "i_understand_the_risks": True,
            "cautious": True,
            "tracks": ["t-1"],
            "diff_csv": str(_empty_diff(tmp_path)),
        },
    )
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["code"] == "SAFETY_ABORT"
    assert "Rekordbox is running" in detail["message"]


def test_live_ratings_apply_without_acknowledgement_returns_422_live_write_refused(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live ratings apply without the risk acknowledgement is refused before any write.

    [if] i_understand_the_risks is absent on a live ratings request [then] 422 with code LIVE_WRITE_REFUSED and no writer call, [else stop].
    """
    monkeypatch.setenv("MDT_REKORDBOX_WRITEBACK_ENABLED", "1")
    calls: list[object] = []
    monkeypatch.setattr(apply_ratings, "live_run", lambda *a, **k: calls.append(a) or 0)
    resp = client.post(
        _RATINGS_URL,
        json={"dry_run": False, "live": True, "diff_csv": str(_empty_diff(tmp_path))},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "LIVE_WRITE_REFUSED"
    assert calls == []


def test_dry_run_ratings_apply_with_no_target_rows_returns_empty_summary(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dry-run over a diff with no target rows answers 200 with a zero count.

    [if] a dry-run ratings diff has no target rows [then] 200 with dry_run true, row_count 0, an empty summary and no writer call, [else stop].
    """
    calls: list[object] = []
    monkeypatch.setattr(apply_ratings, "live_run", lambda *a, **k: calls.append(a) or 0)
    resp = client.post(_RATINGS_URL, json={"dry_run": True, "diff_csv": str(_empty_diff(tmp_path))})
    assert resp.status_code == 200
    assert resp.json() == {"dry_run": True, "row_count": 0, "summary": {}}
    assert calls == []


@pytest.mark.requirement("PLATFORM-16195")
@pytest.mark.parametrize("prefer", ["rb", "djay", "newest"])
def test_ratings_apply_accepts_all_documented_fields(client: TestClient, tmp_path: Path, prefer: str) -> None:
    """All documented ratings apply fields remain accepted by the HTTP model.

    [if] an apply request uses documented fields [then] the real dry run succeeds, [else stop].
    """
    resp = client.post(
        _RATINGS_URL,
        json={
            "dry_run": True,
            "diff_csv": str(_empty_diff(tmp_path)),
            "live": False,
            "cautious": False,
            "bulk": False,
            "tracks": ["t-1"],
            "i_understand_the_risks": True,
            "prefer": prefer,
        },
    )
    assert resp.status_code == 200
    assert resp.json() == {"dry_run": True, "row_count": 0, "summary": {}}


@pytest.mark.requirement("PLATFORM-16195")
@pytest.mark.parametrize(
    "unknown_key",
    ["unexpected", "cautios", "bulkk", "preffer", "i_understand_the_risk"],
)
@pytest.mark.parametrize("live", [False, True])
def test_ratings_apply_rejects_unknown_fields_before_side_effects(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    unknown_key: str,
    live: bool,
) -> None:
    """Unknown ratings apply fields fail before the writeback or service boundary.

    [if] an apply field is unknown [then] reject before effects, [else stop].
    """
    writeback_calls: list[str] = []
    apply_calls: list[dict[str, object]] = []

    def _run_ratings_apply(**kwargs: object) -> dict[str, object]:
        apply_calls.append(kwargs)
        return {}

    def _require_writeback_enabled(surface: str) -> None:
        writeback_calls.append(surface)

    monkeypatch.setattr(rb_djay_sync, "require_writeback_enabled", _require_writeback_enabled)
    monkeypatch.setattr(rb_djay_sync, "run_ratings_apply", _run_ratings_apply)
    body: dict[str, object] = {
        "dry_run": not live,
        "diff_csv": str(_empty_diff(tmp_path)),
        "live": live,
        "cautious": live,
        "bulk": False,
        "tracks": ["t-1"],
        "i_understand_the_risks": True,
        "prefer": "newest",
    }
    body[unknown_key] = True

    resp = client.post(_RATINGS_URL, json=body)

    assert resp.status_code == 422
    detail = next(error for error in resp.json()["detail"] if error["loc"] == ["body", unknown_key])
    assert detail["type"] == "extra_forbidden"
    assert writeback_calls == []
    assert apply_calls == []


@pytest.mark.requirement("PLATFORM-16195")
def test_ratings_apply_rejects_misspelled_acknowledgement(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A misspelled live acknowledgement is request validation, not a service refusal.

    [if] the acknowledgement is misspelled [then] reject before the live gate, [else stop].
    """
    writeback_calls: list[str] = []
    apply_calls: list[dict[str, object]] = []

    def _run_ratings_apply(**kwargs: object) -> dict[str, object]:
        apply_calls.append(kwargs)
        return {}

    def _require_writeback_enabled(surface: str) -> None:
        writeback_calls.append(surface)

    monkeypatch.setattr(rb_djay_sync, "require_writeback_enabled", _require_writeback_enabled)
    monkeypatch.setattr(rb_djay_sync, "run_ratings_apply", _run_ratings_apply)
    body = {
        "dry_run": False,
        "diff_csv": str(_empty_diff(tmp_path)),
        "live": True,
        "cautious": True,
        "bulk": False,
        "tracks": ["t-1"],
        "i_understand_the_risk": True,
        "prefer": "newest",
    }

    resp = client.post(_RATINGS_URL, json=body)

    assert resp.status_code == 422
    detail = next(error for error in resp.json()["detail"] if error["loc"] == ["body", "i_understand_the_risk"])
    assert detail["type"] == "extra_forbidden"
    assert writeback_calls == []
    assert apply_calls == []
