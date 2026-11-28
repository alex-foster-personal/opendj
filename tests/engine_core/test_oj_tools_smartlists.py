"""OJ's smartlist tools against a real engine on loopback (oj_tool_rig).

[if] a smartlist tool drops the rule, needs the model's etag or hides an engine refusal [then] OJ cannot edit smartlists, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from tests.engine_core.oj_tool_rig import OjRig, oj_rig

#: The seed's BPMs are 124, 140 and 122: this rule matches oj-001 and oj-002.
FAST_RULE: dict[str, Any] = {"field": "bpm", "op": ">=", "value": 123}
#: Matches only oj-003 (122 BPM), so a rule change is visible in the members.
SLOW_RULE: dict[str, Any] = {
    "op": "and",
    "children": [{"field": "bpm", "op": ">=", "value": 120}, {"field": "bpm", "op": "<=", "value": 123}],
}


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    with oj_rig(tmp_path_factory.mktemp("oj-smartlists")) as running:
        yield running


def _listed(rig: OjRig, name: str) -> dict[str, Any]:
    matches = [item for item in rig.run_tool("smartlist_list", {})["items"] if item["name"] == name]
    assert len(matches) == 1, matches
    return matches[0]


def _member_ids(rig: OjRig, smartlist_id: str) -> list[str]:
    return [row["stable_id"] for row in rig.run_tool("smartlist_tracks", {"smartlist_id": smartlist_id})["items"]]


def test_created_smartlist_is_listed_with_its_count(rig: OjRig) -> None:
    """[if] OJ creates a smartlist with a valid rule [then] smartlist_list shows it with its count, [else stop]."""
    created = rig.run_tool("smartlist_create", {"name": "Fast ones", "rule": FAST_RULE, "order_by": "bpm asc"})
    assert created["name"] == "Fast ones" and created["rule"] == FAST_RULE
    assert isinstance(created["etag"], str) and created["etag"]
    listed = _listed(rig, "Fast ones")
    assert listed["id"] == created["id"]
    assert listed["count"] == 2
    assert set(listed) == {"id", "name", "rule", "rule_summary", "order_by", "count"}


def test_smartlist_tracks_returns_trimmed_members_in_rule_order(rig: OjRig) -> None:
    """[if] smartlist_tracks reads a bpm-ascending smartlist [then] it answers the matching ids in order, trimmed rows, [else stop]."""
    created = rig.run_tool("smartlist_create", {"name": "Fast ordered", "rule": FAST_RULE, "order_by": "bpm asc"})
    result = rig.run_tool("smartlist_tracks", {"smartlist_id": created["id"], "limit": 10})
    assert result["total"] == 2
    assert [row["stable_id"] for row in result["items"]] == ["oj-001", "oj-002"]
    assert result["items"][0] == {
        "stable_id": "oj-001",
        "title": "Night Drive",
        "artist": "Tamsin Quell",
        "bpm": 124.0,
        "key": None,
        "rating": 4,
        "genre": None,
        "duration_ms": 300_000,
    }


def test_update_lands_without_the_model_supplying_an_etag(rig: OjRig) -> None:
    """[if] OJ updates the rule of an existing smartlist [then] the change lands without the model supplying an etag, [else stop]."""
    created = rig.run_tool("smartlist_create", {"name": "Moving target", "rule": FAST_RULE})
    updated = rig.run_tool("smartlist_update", {"smartlist_id": created["id"], "rule": SLOW_RULE, "name": "Slow ones"})
    assert updated["rule"] == SLOW_RULE and updated["name"] == "Slow ones"
    assert updated["etag"] != created["etag"]
    assert _listed(rig, "Slow ones")["count"] == 1
    assert _member_ids(rig, created["id"]) == ["oj-003"]


@pytest.mark.parametrize("tool", ["smartlist_create", "smartlist_update"])
def test_rule_refused_by_the_engine_fails_invalid_arguments_with_its_detail(rig: OjRig, tool: str) -> None:
    """[if] the rule is rejected by the engine [then] the tool fails invalid_arguments carrying the engine detail, [else stop]."""
    target = rig.run_tool("smartlist_create", {"name": f"Refusal target {tool}", "rule": FAST_RULE})
    bad_rule = {"field": "mystery", "op": "=", "value": "x"}
    args = (
        {"name": f"Bad {tool}", "rule": bad_rule}
        if tool == "smartlist_create"
        else {"smartlist_id": target["id"], "rule": bad_rule}
    )
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool(tool, args)
    assert caught.value.code == "invalid_arguments"
    assert "422" in caught.value.message and "SMARTLIST_RULE_INVALID" in caught.value.message
    assert "mystery" in caught.value.message
    assert _listed(rig, f"Refusal target {tool}")["rule"] == FAST_RULE


@pytest.mark.parametrize(
    ("tool", "gate"),
    [
        ("smartlist_list", "read"),
        ("smartlist_tracks", "read"),
        ("smartlist_create", "confirm"),
        ("smartlist_update", "confirm"),
    ],
)
def test_write_tools_are_confirm_gated_and_reads_are_not(rig: OjRig, tool: str, gate: str) -> None:
    """[if] a write tool is called [then] its gate is confirm, while the two reads stay read, [else stop]."""
    assert rig.tool(tool).gate == gate


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("smartlist_create", {"name": "No rule"}),
        ("smartlist_create", {"name": "List rule", "rule": [FAST_RULE]}),
        ("smartlist_create", {"name": " ", "rule": FAST_RULE}),
        ("smartlist_update", {"rule": FAST_RULE}),
        ("smartlist_tracks", {"smartlist_id": "x", "limit": 0}),
    ],
)
def test_bad_arguments_fail_before_any_call(rig: OjRig, tool: str, args: dict[str, Any]) -> None:
    """[if] a smartlist tool gets no rule, a non-object rule, a blank name or no id [then] it fails invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool(tool, args)
    assert caught.value.code == "invalid_arguments"


def test_tracks_of_an_unknown_id_fails_engine_error_naming_404(rig: OjRig) -> None:
    """[if] smartlist_tracks gets an unknown id [then] the tool fails engine_error naming 404, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("smartlist_tracks", {"smartlist_id": "no-such-smartlist"})
    assert caught.value.code == "engine_error"
    assert "404" in caught.value.message
