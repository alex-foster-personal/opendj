"""OJ's hot_cues_list, hot_cue_set and hot_cue_clear against a real engine on loopback (oj_tool_rig).

[if] a hot cue tool writes the wrong slot, skips If-Match or runs ungated [then] OJ silently moves the user's cues, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, get_args

import pytest

from apps.adapters.rekordbox import config as rb_config
from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.api import get_agent_tools
from apps.engine_core.assistant.oj_tools.hot_cues import SLOTS
from apps.webui.server.routes.rb_hot_cues import HotCueSlot
from tests.engine_core.oj_tool_rig import OjRig, oj_rig

#: Nothing listens here, so any request a tool sent would fail engine_unreachable, not invalid_arguments.
_NO_ENGINE = "http://127.0.0.1:9"


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    # The hot cue routes resolve a track through rekordbox's config paths, not the app's
    # state_db_path, so point both at this rig: never the machine's own library.
    root = tmp_path_factory.mktemp("oj-hot-cues")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(rb_config, "STATE_DB", root / "state.db")
        patch.setattr(rb_config, "MASTER_PLAIN_DB", root / "no-master.db")
        with oj_rig(root) as running:
            yield running


def _cues(rig: OjRig, stable_id: str) -> dict[str, Any]:
    result = rig.run_tool("hot_cues_list", {"stable_id": stable_id})
    assert [row["slot"] for row in result["slots"]] == list(SLOTS)
    return {row["slot"]: row["cue"] for row in result["slots"]}


def test_set_hot_cue_a_then_the_list_shows_it_at_32000_ms(rig: OjRig) -> None:
    """[if] OJ sets hot cue A at 32000 ms on a track [then] hot_cues_list shows slot A at 32000 ms, [else stop]."""
    assert _cues(rig, "oj-001")["A"] is None
    result = rig.run_tool("hot_cue_set", {"stable_id": "oj-001", "slot": "A", "in_ms": 32000})
    assert result["cue"]["in_ms"] == 32000
    cues = _cues(rig, "oj-001")
    assert cues["A"] == {"in_ms": 32000, "out_ms": None, "is_loop": False, "comment": None, "color_table_index": None}
    assert all(cues[slot] is None for slot in SLOTS[1:])


def test_clear_empties_the_slot_it_was_set_on(rig: OjRig) -> None:
    """[if] OJ sets then clears hot cue A [then] hot_cues_list shows slot A empty, [else stop]."""
    rig.run_tool("hot_cue_set", {"stable_id": "oj-002", "slot": "A", "in_ms": 32000})
    assert _cues(rig, "oj-002")["A"]["in_ms"] == 32000
    assert rig.run_tool("hot_cue_clear", {"stable_id": "oj-002", "slot": "A"})["cue"] is None
    assert _cues(rig, "oj-002")["A"] is None


def test_a_loop_hot_cue_keeps_its_end_and_label(rig: OjRig) -> None:
    """[if] OJ sets slot c with out_ms and a comment [then] slot C lists as a loop with both kept, [else stop]."""
    rig.run_tool("hot_cue_set", {"stable_id": "oj-003", "slot": "c", "in_ms": 8000, "out_ms": 16000, "comment": "drop"})
    assert _cues(rig, "oj-003")["C"] == {
        "in_ms": 8000,
        "out_ms": 16000,
        "is_loop": True,
        "comment": "drop",
        "color_table_index": None,
    }


@pytest.mark.parametrize("slot", ["I", "Z", "", "AB", 1, None])
@pytest.mark.parametrize("tool", ["hot_cue_set", "hot_cue_clear"])
def test_a_slot_outside_the_engine_range_fails_before_any_request(tool: str, slot: object) -> None:
    """[if] a write tool gets a slot outside A-H [then] it fails invalid_arguments with no engine listening, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        OjRig(base_url=_NO_ENGINE).run_tool(tool, {"stable_id": "oj-001", "slot": slot, "in_ms": 1000})
    assert caught.value.code == "invalid_arguments"


@pytest.mark.parametrize("args", [{}, {"in_ms": -1}, {"in_ms": True}, {"in_ms": 1.5}, {"in_ms": 1, "comment": " "}])
def test_hot_cue_set_with_a_bad_position_or_label_fails_before_any_request(args: dict[str, object]) -> None:
    """[if] hot_cue_set gets no, a negative, a boolean or a fractional in_ms, or a blank comment [then] it fails invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        OjRig(base_url=_NO_ENGINE).run_tool("hot_cue_set", {"stable_id": "oj-001", "slot": "A", **args})
    assert caught.value.code == "invalid_arguments"


def test_the_tool_slots_are_the_engine_route_slots() -> None:
    """[if] SLOTS drifts from the route's HotCueSlot literal [then] OJ refuses a real slot or sends a 422, [else stop]."""
    assert get_args(HotCueSlot) == SLOTS


def test_write_tools_are_gated_confirm_and_the_list_is_read() -> None:
    """[if] hot_cue_set or hot_cue_clear is not gated confirm [then] OJ changes cues without the user's approval, [else stop]."""
    gates = {tool.name: tool.gate for tool in get_agent_tools()}
    assert gates["hot_cue_set"] == "confirm"
    assert gates["hot_cue_clear"] == "confirm"
    assert gates["hot_cues_list"] == "read"


def test_an_unknown_track_fails_engine_error_naming_404(rig: OjRig) -> None:
    """[if] hot_cues_list gets an unknown id [then] the tool fails engine_error naming 404, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("hot_cues_list", {"stable_id": "no-such/track"})
    assert caught.value.code == "engine_error"
    assert "-> 404" in caught.value.message


def test_rig_paths_are_isolated(rig: OjRig) -> None:
    """[if] the rig left rekordbox's STATE_DB on the real library [then] these writes hit the user's cues, [else stop]."""
    assert "oj-hot-cues" in str(rb_config.STATE_DB)
