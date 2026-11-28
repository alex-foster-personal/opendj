"""BC3 Grok draft, lenses, and sidecar persistence (issue #11177)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from apps.tags import apply as tags_apply
from apps.tags.dirty_metadata import eval_case_track, load_dirty_metadata_cases
from apps.tags.dirty_metadata_bc3 import (
    bc3_process_track,
    lens_overwrite_risk,
    rerun_splits,
    run_bc3_batch,
)
from apps.tags.title_fix import Proposal, Track, regex_propose
from apps.tags.title_fix_rows import BC3_GROK_SOURCE, BC3_LENS_OVERWRITE
from apps.tags.title_fix_store import ProposalFilter, ProposalStore, StorePaths
from apps.tags import bc3_xai


def _store(tmp_path: Path) -> ProposalStore:
    return ProposalStore(StorePaths(tmp_path / "data" / "state" / "state.db"))


def _draft_for_eval_case(case: dict) -> tuple[dict[str, str], str]:
    track = eval_case_track(case)
    proposal = regex_propose(track)
    return {"title": proposal.title, "artist": proposal.artist}, "mock-grok"


@pytest.mark.requirement("META-13561")
def test_overwrite_risk_fails_must_not_overwrite_eval() -> None:
    """[if] BC3 overwrite-risk sees must_not_overwrite [then] lens fails, [else stop]."""
    row = next(c for c in load_dirty_metadata_cases() if "must_not_overwrite" in c.get("tags", ()))
    track = eval_case_track(row)
    proposal = Proposal(track.artist, "Mutated Title")
    lens = lens_overwrite_risk(track, proposal, eval_tags=row.get("tags", ()))
    assert not lens.ok and lens.name == BC3_LENS_OVERWRITE


@pytest.mark.requirement("META-13561")
def test_batch_fanout_calls_grok_once_per_dirty_candidate(tmp_path: Path) -> None:
    """[if] N heuristic candidates run in one batch [then] Grok is called N times, [else stop]."""
    cases = [c for c in load_dirty_metadata_cases() if c["expect_candidate"]][:3]
    tracks = [eval_case_track(c) for c in cases]
    calls: list[str] = []

    def counting_draft(**kwargs: object) -> tuple[dict[str, str], str]:
        title = str(kwargs.get("title", ""))
        calls.append(title)
        return _draft_for_eval_case({"title": title, "artist": str(kwargs.get("artist", "")), "id": "x"})

    store = _store(tmp_path)
    summary, results = run_bc3_batch(store, tracks, draft_fn=counting_draft)
    assert summary.processed == len(cases)
    assert len(calls) == len(cases), "if one giant prompt then call count would not match N"
    assert all(r.persisted for r in results)


@pytest.mark.requirement("META-13561")
def test_bc3_persists_proposal_with_provenance(tmp_path: Path) -> None:
    """[if] BC3 passes all lenses [then] sidecar proposal has bc3 provenance, [else stop]."""
    case = next(c for c in load_dirty_metadata_cases() if c["id"] == "dirty-01")
    track = eval_case_track(case)
    store = _store(tmp_path)
    _, results = run_bc3_batch(store, [track], draft_fn=lambda **_: _draft_for_eval_case(case))
    assert results[0].persisted and results[0].proposal_id
    rows, total = store.list_proposals(ProposalFilter(state="pending", limit=10))
    assert total == 1
    row = rows[0]
    assert row.source == BC3_GROK_SOURCE
    assert row.proposed_title != row.original_title or row.proposed_artist != row.original_artist
    assert any(note.startswith("bc3:") for note in row.notes)


@pytest.mark.requirement("META-13561")
def test_vendor_dbs_stay_byte_identical_and_apply_never_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] BC3 batch finishes [then] vendor DB bytes unchanged and apply uncalled, [else stop]."""
    rb = tmp_path / "rekordbox" / "master.db"
    dj = tmp_path / "djay" / "MediaLibrary.db"
    rb.parent.mkdir(parents=True)
    dj.parent.mkdir(parents=True)
    rb.write_bytes(b"rekordbox-fixture-bytes")
    dj.write_bytes(b"djay-fixture-bytes")
    before = {rb: hashlib.sha256(rb.read_bytes()).hexdigest(), dj: hashlib.sha256(dj.read_bytes()).hexdigest()}

    def explode(*_a: object, **_k: object) -> None:
        raise AssertionError("tags apply must not run during BC3 v0")

    monkeypatch.setattr(tags_apply, "run_apply", explode)
    case = next(c for c in load_dirty_metadata_cases() if c["id"] == "dirty-02")
    store = _store(tmp_path)
    run_bc3_batch(store, [eval_case_track(case)], draft_fn=lambda **_: _draft_for_eval_case(case))
    after = {rb: hashlib.sha256(rb.read_bytes()).hexdigest(), dj: hashlib.sha256(dj.read_bytes()).hexdigest()}
    assert before == after


@pytest.mark.requirement("META-13561")
def test_xai_api_key_unset_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] XAI_API_KEY is unset [then] bc3_process_track raises, [else stop]."""
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    case = next(c for c in load_dirty_metadata_cases() if c["expect_candidate"])
    track = eval_case_track(case)
    with pytest.raises(RuntimeError, match="XAI_API_KEY"):
        bc3_process_track(track)


def test_rerun_splits_runs_title_fix_regex() -> None:
    """[if] Grok draft is fed back through SPLIT [then] artist-split may apply, [else stop]."""
    track = Track("t", "Vessel Choir - Ember Tide [Official Music Video]", "", filename="a.mp3")
    proposal = rerun_splits(track, title="Vessel Choir - Ember Tide", artist="")
    split = regex_propose(Track("t", "Vessel Choir - Ember Tide", ""))
    assert proposal.artist == split.artist and proposal.title == split.title


def test_draft_dirty_metadata_json_validates_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] xAI returns bad JSON keys [then] draft_dirty_metadata_json raises, [else stop]."""
    monkeypatch.setenv("XAI_API_KEY", "sk-test")

    def fake_chat(**_kwargs: object) -> tuple[dict[str, str], str]:
        return {"title": "Ok"}, "m"

    monkeypatch.setattr(bc3_xai.xai_json, "chat_json", fake_chat)
    with pytest.raises(RuntimeError, match="artist"):
        bc3_xai.draft_dirty_metadata_json(title="a", artist="b")
