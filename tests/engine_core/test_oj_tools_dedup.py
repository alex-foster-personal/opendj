"""OJ's dedup_clusters, dedup_decide, dedup_apply and dedup_undo against a real engine on loopback (oj_tool_rig).

[if] a dedup tool skips If-Match, drops cues unasked or runs ungated [then] OJ rewrites playlists the user did not approve, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.adapters.rekordbox import config as rb_config
from apps.dedup import schema as dedup_schema
from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.api import get_agent_tools
from apps.shared import paths as shared_paths
from apps.shared import platform_paths
from apps.webui.server import dedup_decisions
from apps.webui.server.routes import dedup_review
from tests.engine_core.oj_tool_rig import SEED_TRACKS, OjRig, SeedTrack, oj_rig

#: Nothing listens here, so any request a tool sent would fail engine_unreachable, not invalid_arguments.
_NO_ENGINE = "http://127.0.0.1:9"

#: Two lower-bitrate copies, each clustered with a seeded original.
_COPIES = (
    SeedTrack("oj-001-128k", "Night Drive (128k)", "Tamsin Quell", bpm=124.0),
    SeedTrack("oj-002-128k", "Night Shift (128k)", "Oxide Lane", bpm=140.0),
)
#: cluster_id -> (survivor, alias); cluster 1 is applied and undone, cluster 2 only decided.
_CLUSTERS = {1: ("oj-001", "oj-001-128k"), 2: ("oj-002", "oj-002-128k")}


def _seed_clusters(db_path: Path, audio_dir: Path) -> None:
    """Materialized clusters as a finished scan leaves them; the paths are temp-dir names, never real files."""
    conn = dedup_schema.ensure_schema(db_path)
    try:
        for cluster_id, (survivor, alias) in _CLUSTERS.items():
            conn.execute(
                "INSERT INTO duplicate_clusters (cluster_id, canonical_stable_id, canonical_path, rationale, basis, "
                "flagged_manual_review) VALUES (?, ?, ?, ?, ?, ?)",
                (cluster_id, survivor, str(audio_dir / f"{survivor}.flac"), "bitrate=1411", "fingerprint", 0),
            )
            conn.execute(
                "INSERT INTO track_aliases (alias_stable_id, alias_path, cluster_id, canonical_stable_id, similarity) "
                "VALUES (?, ?, ?, ?, ?)",
                (alias, str(audio_dir / f"{alias}.mp3"), cluster_id, survivor, 0.97),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    # The dedup routes read the data dir from MDT_DATA_DIR, the decision store from a module global and cue
    # presence from rekordbox's config paths, not the app's state_db_path: point every one at this rig.
    root = tmp_path_factory.mktemp("oj-dedup")
    data_dir = root / "data"
    dedup_db = data_dir / "dedup" / "phase7.sqlite"
    decisions = root / "review-decisions.json"
    _seed_clusters(dedup_db, root / "audio")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(platform_paths.DATA_DIR_ENV, str(data_dir))
        patch.setattr(shared_paths, "DEDUP_FALLBACK_DB", dedup_db)
        patch.setattr(dedup_decisions, "DECISIONS_FILE", decisions)
        patch.setattr(dedup_review, "DECISIONS_FILE", decisions)
        patch.setattr(rb_config, "STATE_DB", root / "state.db")
        patch.setattr(rb_config, "MASTER_PLAIN_DB", root / "no-master.db")
        with oj_rig(root, tracks=SEED_TRACKS + _COPIES) as running:
            yield running


def _cluster(rig: OjRig, cluster_id: int) -> dict[str, Any]:
    listed = rig.run_tool("dedup_clusters", {})
    return next(cluster for cluster in listed["clusters"] if cluster["cluster_id"] == cluster_id)


def _playlist_with(rig: OjRig, name: str, stable_ids: list[str]) -> str:
    created = httpx.post(f"{rig.base_url}/api/v1/playlists", json={"name": name})
    created.raise_for_status()
    playlist_id = created.json()["playlist_id"]
    filled = httpx.put(
        f"{rig.base_url}/api/v1/playlists/{playlist_id}/tracks",
        json={"stable_ids": stable_ids},
        headers={"If-Match": created.headers["ETag"]},
    )
    filled.raise_for_status()
    return str(playlist_id)


def _items(rig: OjRig, playlist_id: str) -> list[str]:
    answer = httpx.get(f"{rig.base_url}/api/v1/playlists/{playlist_id}")
    answer.raise_for_status()
    return list(answer.json()["items"])


def test_a_seeded_cluster_is_listed_with_its_members(rig: OjRig) -> None:
    """[if] the library has a seeded duplicate cluster [then] dedup_clusters lists it with its members, [else stop]."""
    listed = rig.run_tool("dedup_clusters", {})
    assert listed["total"] == 2
    assert listed["etag"].startswith('"')
    cluster = next(cluster for cluster in listed["clusters"] if cluster["cluster_id"] == 1)
    assert cluster["survivor_stable_id"] == "oj-001"
    assert cluster["cluster_key"].startswith("sha256:")
    assert sorted(cluster["members"], key=lambda member: member["stable_id"]) == [
        {"stable_id": "oj-001", "title": "Night Drive", "artist": "Tamsin Quell", "cue_count": 0},
        {"stable_id": "oj-001-128k", "title": "Night Drive (128k)", "artist": "Tamsin Quell", "cue_count": 0},
    ]


def test_apply_then_undo_puts_the_cluster_back_as_it_was(rig: OjRig) -> None:
    """[if] OJ applies a survivor and then undoes [then] the playlist and the cluster are back as they were, [else stop]."""
    before = _cluster(rig, 1)
    playlist_id = _playlist_with(rig, "Dedup round trip", ["oj-001-128k", "oj-003", "oj-001-128k"])
    applied = rig.run_tool("dedup_apply", {"cluster_id": 1, "survivor": "oj-001", "confirm_cue_loss": False})
    assert applied["playlists"] == [{"playlist_id": playlist_id, "name": "Dedup round trip"}]
    assert _items(rig, playlist_id) == ["oj-001", "oj-003", "oj-001"]
    assert _cluster(rig, 1)["decision"] == {"action": "merge", "survivor": "oj-001", "pending_apply": False}
    undone = rig.run_tool("dedup_undo", {"cluster_id": 1})
    assert undone["playlist_ids"] == [playlist_id]
    assert _items(rig, playlist_id) == ["oj-001-128k", "oj-003", "oj-001-128k"]
    after = _cluster(rig, 1)
    assert after["members"] == before["members"]
    assert after["cluster_key"] == before["cluster_key"]
    assert after["decision"] == {"action": "merge", "survivor": "oj-001", "pending_apply": True}


def test_decide_records_a_pending_decision_under_the_fresh_etag(rig: OjRig) -> None:
    """[if] OJ records skip on a cluster [then] dedup_clusters shows it pending with a new etag, [else stop]."""
    old_etag = rig.run_tool("dedup_clusters", {})["etag"]
    decided = rig.run_tool("dedup_decide", {"cluster_id": 2, "action": "skip"})
    assert decided["survivor"] == "oj-002"
    assert decided["etag"] != old_etag
    listed = rig.run_tool("dedup_clusters", {})
    assert listed["etag"] == decided["etag"]
    assert _cluster(rig, 2)["decision"] == {"action": "skip", "survivor": "oj-002", "pending_apply": True}


@pytest.mark.parametrize("confirm_cue_loss", [None, "yes", 1])
def test_apply_without_a_boolean_confirm_cue_loss_fails_before_any_request(confirm_cue_loss: object) -> None:
    """[if] confirm_cue_loss is missing or not a boolean [then] dedup_apply fails invalid_arguments before any request, [else stop]."""
    args: dict[str, Any] = {"cluster_id": 1, "survivor": "oj-001"}
    if confirm_cue_loss is not None:
        args["confirm_cue_loss"] = confirm_cue_loss
    with pytest.raises(ToolFailure) as caught:
        OjRig(base_url=_NO_ENGINE).run_tool("dedup_apply", args)
    assert caught.value.code == "invalid_arguments"
    assert "confirm_cue_loss" in caught.value.message


@pytest.mark.parametrize(
    "args", [{"action": "merge"}, {"cluster_id": 0, "action": "merge"}, {"cluster_id": 1, "action": "delete"}]
)
def test_decide_with_a_bad_cluster_or_action_fails_before_any_request(args: dict[str, Any]) -> None:
    """[if] dedup_decide gets no or a zero cluster_id, or an unknown action [then] it fails invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        OjRig(base_url=_NO_ENGINE).run_tool("dedup_decide", args)
    assert caught.value.code == "invalid_arguments"


def test_an_unknown_cluster_fails_engine_error_naming_404(rig: OjRig) -> None:
    """[if] dedup_undo gets a cluster_id the engine does not list [then] it fails engine_error naming 404, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("dedup_undo", {"cluster_id": 999})
    assert caught.value.code == "engine_error"
    assert "-> 404" in caught.value.message


def test_write_tools_are_gated_confirm_and_the_list_is_read() -> None:
    """[if] a dedup write tool is not gated confirm [then] OJ rewrites playlists without the user's approval, [else stop]."""
    gates = {tool.name: tool.gate for tool in get_agent_tools()}
    assert {name: gates[name] for name in ("dedup_decide", "dedup_apply", "dedup_undo")} == dict.fromkeys(
        ("dedup_decide", "dedup_apply", "dedup_undo"), "confirm"
    )
    assert gates["dedup_clusters"] == "read"


def test_rig_paths_are_isolated(rig: OjRig) -> None:
    """[if] the rig left the decision store or data dir on the real library [then] these writes hit the user's data, [else stop]."""
    assert "oj-dedup" in str(dedup_decisions.DECISIONS_FILE)
    assert "oj-dedup" in str(dedup_review.dedup_db_path())
    assert "oj-dedup" in str(rb_config.STATE_DB)
