"""OJ's title-fix review tools against a real engine on loopback (oj_tool_rig).

Proposals are seeded through the title-fix store's own writer (``create_scan`` plus
``add_verdict``, as ``tests/test_title_fix_store_recovery.py`` does), beside the rig's
temp state.db, so no scan runs and no model is called. Apply writes the temp state.db
only: the route resolves its database from ``app.state.state_db_path``, never a global.

[if] OJ applies a fix it cannot undo, or starts a paid scan [then] the user's titles change for good, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.api import ALL_TOOLS
from apps.engine_core.assistant.oj_tools import title_fix
from apps.tags.title_fix import Proposal, Track, Verdict
from apps.tags.title_fix_store import ProposalStore, StorePaths
from tests.engine_core.oj_tool_rig import OjRig, SeedTrack, oj_rig

ARTIST = "Tamsin Quell"
#: Two tracks with metadata jammed into the title, and the clean titles a scan proposed.
DIRTY: dict[str, tuple[str, str]] = {
    "tf-001": ("Night Drive 8A 124", "Night Drive"),
    "tf-002": ("Morning Glass 5A 122", "Morning Glass"),
}


@dataclass(frozen=True)
class Seeded:
    """A running engine and the proposal id seeded for each track."""

    rig: OjRig
    proposal_ids: dict[str, str]


def _seed_proposals(state_db: Path) -> dict[str, str]:
    """One pending proposal per DIRTY track, written by the store's own writer; returns stable_id -> proposal_id."""
    store = ProposalStore(StorePaths(state_db))
    scan = store.create_scan(len(DIRTY), 0.5)
    ids: dict[str, str] = {}
    for stable_id, (raw, clean) in DIRTY.items():
        verdict = Verdict("fixed", ARTIST, clean, "regex", Proposal(ARTIST, clean))
        ids[stable_id] = store.add_verdict(scan.scan_id, Track(stable_id, raw, ARTIST), [ARTIST], verdict).proposal_id
    store.update_scan(scan.scan_id, state="done", finished_at="2026-11-13T00:00:00+00:00")
    return ids


@pytest.fixture
def seeded(tmp_path: Path) -> Iterator[Seeded]:
    tracks = [SeedTrack(stable_id, raw, ARTIST) for stable_id, (raw, _) in DIRTY.items()]
    with oj_rig(tmp_path, tracks=tracks) as rig:
        yield Seeded(rig, _seed_proposals(tmp_path / "state.db"))


def _title(rig: OjRig, stable_id: str) -> str:
    return rig.run_tool("track_get", {"stable_id": stable_id})["track"]["title"]


def test_proposals_lists_the_seeded_fixes_trimmed(seeded: Seeded) -> None:
    """[if] seeded proposals exist [then] title_fix_proposals lists them with only the trimmed fields, [else stop]."""
    result = seeded.rig.run_tool("title_fix_proposals", {})
    assert result["total"] == 2
    assert result["counts_by_state"] == {"pending": 2}
    by_track = {item["stable_id"]: item for item in result["items"]}
    assert by_track["tf-001"] == {
        "proposal_id": seeded.proposal_ids["tf-001"],
        "stable_id": "tf-001",
        "state": "pending",
        "original_title": "Night Drive 8A 124",
        "original_artist": ARTIST,
        "proposed_title": "Night Drive",
        "proposed_artist": ARTIST,
        "tags": [],
        "batch_id": None,
    }
    assert set(by_track) == set(DIRTY)


def test_apply_then_undo_puts_the_original_title_back(seeded: Seeded) -> None:
    """[if] OJ applies one proposal then undoes its batch [then] the track title is back to the original, [else stop]."""
    rig = seeded.rig
    applied = rig.run_tool("title_fix_apply", {"proposal_ids": [seeded.proposal_ids["tf-001"]]})
    assert applied["applied"] == [seeded.proposal_ids["tf-001"]] and applied["skipped"] == []
    assert _title(rig, "tf-001") == "Night Drive", "control: the apply must actually change the title"
    assert _title(rig, "tf-002") == "Morning Glass 5A 122", "an unselected proposal must not be applied"
    undone = rig.run_tool("title_fix_undo", {"batch_id": applied["batch_id"]})
    assert undone["applied"] == [seeded.proposal_ids["tf-001"]]
    assert _title(rig, "tf-001") == "Night Drive 8A 124"
    assert rig.run_tool("title_fix_proposals", {"state": "undone"})["items"][0]["stable_id"] == "tf-001"


def test_reject_leaves_the_track_alone_and_marks_the_proposal(seeded: Seeded) -> None:
    """[if] OJ rejects a proposal [then] it reads back rejected and the track keeps its title, [else stop]."""
    rig = seeded.rig
    rejected = rig.run_tool("title_fix_reject", {"proposal_ids": [seeded.proposal_ids["tf-002"]]})
    assert rejected["applied"] == [seeded.proposal_ids["tf-002"]]
    assert _title(rig, "tf-002") == "Morning Glass 5A 122"
    assert [item["stable_id"] for item in rig.run_tool("title_fix_proposals", {"state": "rejected"})["items"]] == [
        "tf-002"
    ]


def test_undo_of_an_unknown_batch_fails_engine_error_naming_404(seeded: Seeded) -> None:
    """[if] title_fix_undo gets a batch id the store never made [then] it fails engine_error naming 404, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        seeded.rig.run_tool("title_fix_undo", {"batch_id": "no-such-batch"})
    assert caught.value.code == "engine_error" and "404" in str(caught.value)


@pytest.mark.parametrize("name", ["title_fix_apply", "title_fix_reject"])
@pytest.mark.parametrize("proposal_ids", [[], None, ["p1", "p1"], [" "]])
def test_bad_proposal_ids_fail_before_any_request(name: str, proposal_ids: object) -> None:
    """[if] proposal_ids is empty, missing, repeated or blank [then] the tool fails invalid_arguments before any request, [else stop]."""
    dead = OjRig(base_url="http://127.0.0.1:1")  # nothing listens: a request would fail engine_unreachable
    with pytest.raises(ToolFailure) as caught:
        dead.run_tool(name, {} if proposal_ids is None else {"proposal_ids": proposal_ids})
    assert caught.value.code == "invalid_arguments"


@pytest.mark.parametrize(
    ("name", "args"),
    [("title_fix_proposals", {"state": "done"}), ("title_fix_undo", {"batch_id": "b", "skip_conflicts": "yes"})],
)
def test_bad_state_or_flag_fails_before_any_request(name: str, args: dict[str, object]) -> None:
    """[if] title_fix_proposals gets an unknown state or undo a non-boolean flag [then] it fails invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        OjRig(base_url="http://127.0.0.1:1").run_tool(name, args)
    assert caught.value.code == "invalid_arguments"


def test_the_collected_module_has_no_scan_or_key_tool() -> None:
    """[if] the module is collected [then] its four tools are registered, writes gated confirm, and none reaches a scan route, [else stop]."""
    registered = {spec.name: spec.gate for spec in ALL_TOOLS}
    assert {spec.name: registered[spec.name] for spec in title_fix.TOOLS} == {
        "title_fix_proposals": "read",
        "title_fix_apply": "confirm",
        "title_fix_reject": "confirm",
        "title_fix_undo": "confirm",
    }
    routes = [value for name, value in vars(title_fix).items() if name.endswith("_PATH")]
    assert routes and not [route for route in routes if "/scans" in route or "/key" in route]
