"""OJ's undo_last against a real engine on loopback (oj_tool_rig), each test on its own fresh state.db.

[if] undo_last undoes an edit the user made by hand or reports an undo that never ran [then] OJ loses the user's work, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.api import get_agent_tools
from tests.engine_core.oj_tool_rig import OjRig, oj_rig

# ----- configuration ------------------------------------------------------
#: A web UI window's undo stack, standing in for the user editing by hand.
HAND_SESSION: str = "webui-by-hand"


# ----- helpers ------------------------------------------------------------
def _catalog(rig: OjRig) -> dict[str, str]:
    """Every tag the engine's catalog lists, name to type, read straight from the engine."""
    answer = httpx.get(f"{rig.base_url}/api/v1/mytags/catalog").raise_for_status().json()
    return {row["name"]: row["type"] for row in answer["tags"]}


def _create_tag_by_hand(rig: OjRig, name: str) -> None:
    """Declare a tag as a web UI window does, on its own undo session."""
    response = httpx.post(
        f"{rig.base_url}/api/v1/mytags", json={"name": name}, headers={"X-Undo-Session": HAND_SESSION}
    )
    response.raise_for_status()


# ----- tests --------------------------------------------------------------
def test_undo_last_after_oj_creates_a_tag_removes_it_from_the_catalog(tmp_path: Path) -> None:
    """[if] OJ creates a tag then calls undo_last [then] the tag is gone from GET /api/v1/mytags/catalog, [else stop]."""
    with oj_rig(tmp_path) as rig:
        created = rig.run_tool("tag_create", {"name": "peak-time"})
        assert "peak-time" in _catalog(rig)
        assert rig.run_tool("undo_last", {}) == {"undo_id": created["undo_id"], "op": "tag.create"}
        assert "peak-time" not in _catalog(rig)


def test_undo_last_with_nothing_in_ojs_session_fails_engine_error_and_keeps_the_hand_edit(tmp_path: Path) -> None:
    """[if] OJ's session has nothing to undo but the user made a tag by hand [then] engine_error naming 404, tag stays, [else stop]."""
    with oj_rig(tmp_path) as rig:
        _create_tag_by_hand(rig, "hand-made")
        before = _catalog(rig)
        with pytest.raises(ToolFailure) as caught:
            rig.run_tool("undo_last", {})
        assert caught.value.code == "engine_error" and "404" in caught.value.message
        assert _catalog(rig) == before and "hand-made" in before


def test_undo_last_is_listed_with_gate_confirm() -> None:
    """[if] undo_last is listed [then] its gate is confirm, so the user approves every undo, [else stop]."""
    gates = {tool.name: tool.gate for tool in get_agent_tools()}
    assert gates["undo_last"] == "confirm"
