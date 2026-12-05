"""HTTP parity tests for SYNC-01..06 rb-djay sync wiring (issue #2764).

[if] rb-djay sync HTTP routes are called [then] status, plan, and apply wiring match SYNC contracts, [else stop].
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.audit import match_rb_djay
from apps.shared.djay_db import DjayTrack
from apps.shared.normalised import NormalisedAnalysis
from apps.sync import apply_ratings, djay_sync_service, safety
from apps.webui.server.routes import rb_djay_sync

pytestmark = pytest.mark.requirement("SYNC-03")


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(rb_djay_sync.router, prefix="/api/v1")
    return TestClient(app)


@pytest.mark.requirement("SYNC-01")
def test_status_includes_fingerprint_flag(client: TestClient) -> None:
    resp = client.get("/api/v1/rb-djay-sync/status")
    assert resp.status_code == 200
    body = resp.json()
    assert "fingerprint_available" in body
    assert "writeback_enabled" in body


@pytest.mark.requirement("SYNC-02")
def test_match_with_injected_tracks(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeRB:
        def __init__(self) -> None:
            self.id = "rb-1"
            self.title = "Song"
            self.artist = "A"
            self.isrc = "USA111"
            self.file_path = tmp_path / "song.mp3"
            self.duration_s = 180.0

    rb = _FakeRB()
    rb.file_path.touch()
    dj = DjayTrack(
        uuid="u-1",
        title="Song",
        artist="A",
        isrc="USA111",
        source_uri="",
        file_path=rb.file_path,
        is_local=True,
        rating=0,
        duration_s=180.0,
        play_count=0,
        color_index=None,
    )

    def _fake_run(**kwargs):  # noqa: ANN003
        out_dir = kwargs["out_dir"]
        result = match_rb_djay.run(
            out_dir=out_dir,
            use_fingerprint=False,
            rb_tracks=[rb],
            dj_tracks=[dj],
        )
        matches_csv = out_dir / "matches.csv"
        return {
            "matches_csv": str(matches_csv),
            "stats": dict(result.stats),
            "matched": len(result.matched),
            "review": len(result.review),
            "rb_only": len(result.rb_only),
            "djay_only": len(result.djay_only),
        }

    monkeypatch.setattr("apps.webui.server.routes.rb_djay_sync.run_match", _fake_run)
    resp = client.post(
        "/api/v1/rb-djay-sync/match",
        json={"use_fingerprint": False, "out_dir": str(tmp_path / "sync")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["matches_csv"].startswith(str(tmp_path))
    assert Path(body["matches_csv"]).exists()


def test_playlist_plan_with_fixture_matches(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    matches = tmp_path / "matches.csv"
    matches.parent.mkdir(parents=True, exist_ok=True)
    with matches.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.writer(fp)
        writer.writerow(
            [
                "rb_id",
                "djay_uuid",
                "confidence",
                "signals_fired",
                "status",
                "rb_title",
                "rb_artist",
                "djay_title",
                "djay_artist",
                "rationale",
            ]
        )

    def _fake_plan(**kwargs):  # noqa: ANN003
        out_dir = kwargs.get("out_dir") or tmp_path / "sync"
        out_dir.mkdir(parents=True, exist_ok=True)
        plan_path = out_dir / "playlist-plan.json"
        plan_path.write_text(
            json.dumps(
                {
                    "generated_at": "2026-09-15T00:00:00+00:00",
                    "match_set_sha256": hashlib.sha256(matches.read_bytes()).hexdigest(),
                    "playlists": [],
                    "djay_only": [],
                }
            ),
            encoding="utf-8",
        )
        return {
            "plan_path": str(plan_path),
            "patch_csv": str(out_dir / "playlist-patch.csv"),
            "diff_md": str(out_dir / "playlist-diff.md"),
            "op_total": 0,
            "summary": {
                "create": 0,
                "update": 0,
                "noop": 0,
                "djay_only_playlists": 0,
                "membership_adds": 0,
                "membership_removes": 0,
            },
        }

    monkeypatch.setattr("apps.webui.server.routes.rb_djay_sync.run_playlist_plan", _fake_plan)
    resp = client.post(
        "/api/v1/rb-djay-sync/playlists/plan",
        json={"matches_path": str(matches)},
    )
    assert resp.status_code == 200
    assert resp.json()["op_total"] == 0


def test_playlist_apply_dry_run(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "apps.webui.server.routes.rb_djay_sync.run_playlist_apply",
        lambda **kwargs: {"dry_run": True, "totals": {"noop": 1}, "playlists": []},
    )
    resp = client.post("/api/v1/rb-djay-sync/playlists/apply", json={"dry_run": True})
    assert resp.status_code == 200
    assert resp.json()["dry_run"] is True


def test_playlist_apply_live_without_risks_flag_is_refused(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/rb-djay-sync/playlists/apply",
        json={"dry_run": False, "live": True, "i_understand_the_risks": False},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "LIVE_WRITE_REFUSED"


@pytest.mark.requirement("SYNC-05")
@pytest.mark.requirement("SYNC-06")
def test_metadata_plan_writes_diff_csv_paths(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    matches = tmp_path / "matches.csv"
    with matches.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.writer(fp)
        writer.writerow(
            [
                "rb_id",
                "djay_uuid",
                "confidence",
                "signals_fired",
                "status",
                "rb_title",
                "rb_artist",
                "djay_title",
                "djay_artist",
                "rationale",
            ]
        )
        writer.writerow(["rb-1", "dj-1", "0.95", "4", "matched", "A", "B", "A", "B", "test"])

    rb_analysis = {
        "rb-1": NormalisedAnalysis(
            uuid_or_id="rb-1",
            source="rb",
            bpm=120.0,
            manual_bpm=None,
            key_camelot="8A",
            color_index=5,
            tags=None,
            modified_at=None,
        )
    }
    djay_analysis = {
        "dj-1": NormalisedAnalysis(
            uuid_or_id="dj-1",
            source="djay",
            bpm=122.0,
            manual_bpm=None,
            key_camelot="8A",
            color_index=6,
            tags=None,
            modified_at=None,
        )
    }

    def _fake_metadata_plan(**kwargs):  # noqa: ANN003
        from apps.audit import sync_diff

        out_dir = kwargs.get("out_dir") or tmp_path / "sync"
        out_dir.mkdir(parents=True, exist_ok=True)
        pairs = [("rb-1", "dj-1")]
        analysis_rows, rating_rows = sync_diff.build_analysis_diff(
            rb_analysis,
            djay_analysis,
            {"rb-1": 4},
            {"dj-1": 5},
            pairs,
            prefer="newest",
        )
        analysis_csv = out_dir / "analysis-diff.csv"
        ratings_csv = out_dir / "ratings-diff.csv"
        sync_diff.write_diff_csv(analysis_rows, analysis_csv)
        sync_diff.write_diff_csv(rating_rows, ratings_csv)
        return {
            "analysis_diff_csv": str(analysis_csv),
            "ratings_diff_csv": str(ratings_csv),
            "analysis_row_count": len(analysis_rows),
            "ratings_row_count": len(rating_rows),
            "analysis_summary": sync_diff.summarise(analysis_rows),
            "ratings_summary": sync_diff.summarise(rating_rows),
            "cue_diff_csv": None,
            "cue_row_count": 0,
        }

    monkeypatch.setattr("apps.webui.server.routes.rb_djay_sync.run_metadata_plan", _fake_metadata_plan)
    resp = client.post(
        "/api/v1/rb-djay-sync/metadata/plan",
        json={"matches_path": str(matches)},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert Path(body["analysis_diff_csv"]).exists()
    assert Path(body["ratings_diff_csv"]).exists()


def test_openapi_contract_contains_rb_djay_sync_paths() -> None:
    schema = json.loads(Path("apps/webui/openapi.json").read_text(encoding="utf-8"))
    paths = [p for p in schema["paths"] if "rb-djay-sync" in p]
    assert paths, "openapi.json must document /api/v1/rb-djay-sync routes"


# ----- ratings apply staged safety (issue #12991) -----

RATINGS_APPLY = "/api/v1/rb-djay-sync/ratings/apply"


@pytest.fixture
def ratings_harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Open the write gate, isolate the rollout stamp and record live_run calls instead of writing."""
    csv_path = tmp_path / "ratings-diff.csv"
    csv_path.write_text(
        "rb_content_id,djay_uuid,field,rb_value,djay_value,resolution,action_hint\n"
        "3,u3,rating,5,3,rb_wins,\n"
        "4,u4,rating,2,1,rb_wins,\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(safety, "_ROLLOUT_STAMP_DIR", tmp_path / "rollout")
    monkeypatch.setattr(rb_djay_sync, "require_writeback_enabled", lambda _s: None)
    monkeypatch.setattr(djay_sync_service, "require_writeback_enabled", lambda _s: None)
    calls: list[set[str] | None] = []

    def _record_live_run(rows: list[dict], **kwargs: Any) -> int:
        """Record the track filter instead of writing any library."""
        calls.append(kwargs.get("only_tracks"))
        return 0

    monkeypatch.setattr(apply_ratings, "live_run", _record_live_run)
    app = FastAPI()
    app.include_router(rb_djay_sync.router, prefix="/api/v1")
    return {
        "client": TestClient(app),
        "calls": calls,
        "csv": str(csv_path),
        "stamp": tmp_path / "rollout" / "apply_ratings.cautious-ok",
    }


def _live_ratings_body(harness: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """Return a live ratings apply body with the risk flag set."""
    return {"dry_run": False, "live": True, "i_understand_the_risks": True, "diff_csv": harness["csv"], **extra}


@pytest.mark.requirement("SYNC-06")
def test_ratings_bulk_without_cautious_stamp_is_refused(ratings_harness: dict[str, Any]) -> None:
    """[if] an HTTP bulk request has no cautious success stamp [then] 409 SAFETY_ABORT and no write, [else stop]."""
    client = ratings_harness["client"]
    resp = client.post(RATINGS_APPLY, json=_live_ratings_body(ratings_harness, bulk=True))
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "SAFETY_ABORT"
    assert ratings_harness["calls"] == []
    assert not ratings_harness["stamp"].exists()

    stamp: Path = ratings_harness["stamp"]
    stamp.parent.mkdir(parents=True)
    stamp.write_text("x\n", encoding="utf-8")
    resp = client.post(RATINGS_APPLY, json=_live_ratings_body(ratings_harness, bulk=True))
    assert resp.status_code == 200
    assert resp.json()["stage"] == "bulk"
    assert ratings_harness["calls"] == [None]


@pytest.mark.requirement("SYNC-06")
def test_ratings_cautious_selected_tracks_only_writes_those_and_stamps(ratings_harness: dict[str, Any]) -> None:
    """[if] an HTTP cautious request has a selected track list [then] only those tracks are written and the stamp is recorded, [else stop]."""
    assert not ratings_harness["stamp"].exists()
    resp = ratings_harness["client"].post(
        RATINGS_APPLY, json=_live_ratings_body(ratings_harness, cautious=True, tracks=["3"])
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["stage"] == "cautious"
    assert body["dry_run"] is False
    assert ratings_harness["calls"] == [{"3"}]
    assert ratings_harness["stamp"].exists()


@pytest.mark.requirement("SYNC-06")
@pytest.mark.parametrize(
    "extra",
    [{"cautious": True}, {"cautious": True, "tracks": []}, {"cautious": True, "bulk": True, "tracks": ["3"]}],
    ids=["no-tracks", "empty-tracks", "cautious-and-bulk"],
)
def test_ratings_cautious_without_tracks_is_refused(ratings_harness: dict[str, Any], extra: dict[str, Any]) -> None:
    """[if] an HTTP cautious request has no track list or also asks for bulk [then] 409 SAFETY_ABORT and no write, [else stop]."""
    resp = ratings_harness["client"].post(RATINGS_APPLY, json=_live_ratings_body(ratings_harness, **extra))
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "SAFETY_ABORT"
    assert ratings_harness["calls"] == []
    assert not ratings_harness["stamp"].exists()


@pytest.mark.requirement("SYNC-06")
@pytest.mark.parametrize(
    "extra",
    [{"dry_run": True, "bulk": True}, {"dry_run": True, "live": True, "i_understand_the_risks": True, "bulk": True}],
    ids=["dry-run", "dry-run-with-live"],
)
def test_ratings_dry_run_bulk_is_a_preview_only(ratings_harness: dict[str, Any], extra: dict[str, Any]) -> None:
    """[if] an HTTP dry-run request asks for bulk mode [then] a preview returns, nothing is written and bulk stays locked, [else stop]."""
    client = ratings_harness["client"]
    resp = client.post(RATINGS_APPLY, json={"diff_csv": ratings_harness["csv"], **extra})
    assert resp.status_code == 200
    body = resp.json()
    assert body["dry_run"] is True
    assert body["row_count"] == 2
    assert "stage" not in body
    assert ratings_harness["calls"] == []
    assert not ratings_harness["stamp"].exists()

    bulk = client.post(RATINGS_APPLY, json=_live_ratings_body(ratings_harness, bulk=True))
    assert bulk.status_code == 409
    assert bulk.json()["detail"]["code"] == "SAFETY_ABORT"
