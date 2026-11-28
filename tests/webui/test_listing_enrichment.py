"""[if] listing rows have title-fix data [then] expose its enrichment, [else stop]."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.shared.state import db as state_db
from apps.tags.title_fix import Proposal, Track, Verdict
from apps.tags.title_fix_store import ProposalStore, StorePaths
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.webui.test_sqlite_backend import ISO

pytestmark = pytest.mark.requirement("META-16326")

SID_WITH = "enrich-proposal-track-00000001"
SID_WITHOUT = "enrich-proposal-track-00000002"


@dataclass(frozen=True)
class _Rig:
    state_db: Path
    rb_vendor: Path
    djay_vendor: Path
    proposal_id: str
    client: TestClient

    def listing_item(self, stable_id: str) -> dict:
        response = self.client.get("/api/v1/tracks", params={"limit": 50})
        assert response.status_code == 200, response.text
        for row in response.json()["items"]:
            if row["stable_id"] == stable_id:
                return row
        raise AssertionError(f"stable_id {stable_id!r} missing from listing")

    def vendor_hashes(self) -> dict[Path, str]:
        return {
            self.rb_vendor: hashlib.sha256(self.rb_vendor.read_bytes()).hexdigest(),
            self.djay_vendor: hashlib.sha256(self.djay_vendor.read_bytes()).hexdigest(),
        }


def _seed_pending_proposal(db_path: Path, stable_id: str) -> str:
    store = ProposalStore(StorePaths(db_path))
    scan = store.create_scan(1, 1.0)
    proposal = Proposal("Clean Artist", "Clean Title", tags=("extended-mix",))
    verdict = Verdict("fixed", "Clean Artist", "Clean Title", "regex", proposal, tags=("extended-mix",))
    row = store.add_verdict(scan.scan_id, Track(stable_id, "Dirty 8A", "Messy"), ["Messy"], verdict)
    store.update_scan(scan.scan_id, state="done", finished_at=datetime.now(UTC).isoformat())
    return row.proposal_id


@pytest.fixture()
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Rig:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    db_path = state_dir / "state.db"
    rb_vendor = tmp_path / "rekordbox" / "master.db"
    djay_vendor = tmp_path / "djay" / "MediaLibrary.db"
    rb_vendor.parent.mkdir(parents=True)
    djay_vendor.parent.mkdir(parents=True)
    rb_vendor.write_bytes(b"rekordbox-fixture-bytes")
    djay_vendor.write_bytes(b"djay-fixture-bytes")

    conn = state_db.open_rw(db_path)
    try:
        for sid, title in ((SID_WITH, "Dirty 8A"), (SID_WITHOUT, "Plain Track")):
            conn.execute(
                "INSERT INTO tracks(stable_id, stable_id_tier, title, artists_json, album, isrc, "
                "duration_ms, file_path, content_hash, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sid,
                    "inferred",
                    title,
                    json.dumps(["Messy"] if sid == SID_WITH else ["Solo"]),
                    None,
                    None,
                    240_000,
                    str(tmp_path / f"{sid}.mp3"),
                    None,
                    ISO,
                    ISO,
                ),
            )
    finally:
        conn.close()

    proposal_id = _seed_pending_proposal(db_path, SID_WITH)

    monkeypatch.setattr(rb_config, "STATE_DB", db_path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", rb_vendor)
    monkeypatch.setattr(rb_config, "LOCAL_WAVEFORM_CACHE_DIR", tmp_path / "wf-cache")

    app = create_app(
        backend=SqliteBackend(db_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        state_db_path=str(db_path),
        mount_frontend=False,
    )
    client = TestClient(app)
    return _Rig(db_path, rb_vendor, djay_vendor, proposal_id, client)


def test_listing_carries_proposed_enrichment(rig: _Rig) -> None:
    """[if] a track has a pending proposal [then] listing shows proposed enrichment, [else stop]."""
    item = rig.listing_item(SID_WITH)
    enrichment = item["enrichment"]
    assert enrichment["state"] == "proposed"
    assert enrichment["fields"] == {
        "proposed_title": "Clean Title",
        "proposed_artist": "Clean Artist",
        "tags": ["extended-mix"],
    }


def test_listing_carries_approved_after_apply(rig: _Rig) -> None:
    """[if] title-fix apply succeeds [then] listing shows approved enrichment, [else stop]."""
    before = rig.vendor_hashes()
    response = rig.client.post("/api/v1/title-fix/apply", json={"proposal_ids": [rig.proposal_id]})
    assert response.status_code == 200, response.text
    assert before == rig.vendor_hashes()
    item = rig.listing_item(SID_WITH)
    assert item["enrichment"]["state"] == "approved"
    assert item["enrichment"]["fields"]["proposed_title"] == "Clean Title"


def test_listing_omits_enrichment_after_reject(rig: _Rig) -> None:
    """[if] a fresh proposal is rejected [then] listing omits enrichment, [else stop]."""
    new_id = _seed_pending_proposal(rig.state_db, SID_WITH)
    before = rig.vendor_hashes()
    response = rig.client.post("/api/v1/title-fix/reject", json={"proposal_ids": [new_id]})
    assert response.status_code == 200, response.text
    assert before == rig.vendor_hashes()
    item = rig.listing_item(SID_WITH)
    assert "enrichment" not in item


def test_listing_omits_enrichment_without_proposal(rig: _Rig) -> None:
    """[if] a track has no sidecar proposal [then] listing omits enrichment, [else stop]."""
    item = rig.listing_item(SID_WITHOUT)
    assert "enrichment" not in item
