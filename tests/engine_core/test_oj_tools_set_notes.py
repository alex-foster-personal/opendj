"""OJ's Set notes tools against a real engine on loopback (oj_tool_rig).

[if] OJ cannot read or write the Set notes pad [then] it dumps set notes into the chat instead, [else stop].
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import httpx
import pytest

from apps.engine_core.assistant import approval_modes as am
from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.oj_tools.set_notes import TOOLS
from tests.engine_core.oj_tool_rig import OjRig, oj_rig

pytestmark = pytest.mark.requirement("OJ-16239")


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    with oj_rig(tmp_path_factory.mktemp("oj-set-notes")) as running:
        yield running


def _playlist_scope() -> str:
    return f"playlist:{uuid.uuid4().hex}"


def test_a_written_note_is_what_the_pad_reads(rig: OjRig) -> None:
    """[if] OJ writes a playlist's set note [then] the pad's own route reads that text, [else stop]."""
    scope = _playlist_scope()
    written = rig.run_tool("set_notes_write", {"scope": scope, "body_md": "1. Open on the vocal", "base_rev": 0})
    assert written["scope"] == scope and written["rev"] >= 1
    pad = httpx.get(f"{rig.base_url}/api/v1/set-notes/{scope}", timeout=15.0).json()
    assert pad["body_md"] == "1. Open on the vocal"
    assert rig.run_tool("set_notes_read", {"scope": scope})["body_md"] == "1. Open on the vocal"


def test_append_keeps_the_owners_text(rig: OjRig) -> None:
    """[if] OJ's append replaces what the owner typed [then] his notes are lost, [else stop]."""
    scope = _playlist_scope()
    rig.run_tool("set_notes_write", {"scope": scope, "body_md": "mine", "base_rev": 0})
    rig.run_tool("set_notes_write", {"scope": scope, "body_md": "OJ's", "append": True})
    assert rig.run_tool("set_notes_read", {"scope": scope})["body_md"] == "mine\n\nOJ's"


def test_an_owner_save_after_ojs_read_conflicts_and_survives(rig: OjRig) -> None:
    """[if] the owner saves after OJ read and OJ replaces with the rev it read [then] his edit is lost silently, [else stop]."""
    scope = _playlist_scope()
    rig.run_tool("set_notes_write", {"scope": scope, "body_md": "v1", "base_rev": 0})
    read_rev = rig.run_tool("set_notes_read", {"scope": scope})["rev"]
    owner = httpx.put(
        f"{rig.base_url}/api/v1/set-notes/{scope}",
        json={
            "body_md": "owner edit",
            "x": None,
            "y": None,
            "w": None,
            "h": None,
            "visible": False,
            "base_rev": read_rev,
        },
        timeout=15.0,
    )
    owner.raise_for_status()
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("set_notes_write", {"scope": scope, "body_md": "OJ from v1", "base_rev": read_rev})
    assert caught.value.code == "engine_error" and "409" in caught.value.message
    assert rig.run_tool("set_notes_read", {"scope": scope})["body_md"] == "owner edit"


def test_a_replace_without_base_rev_is_refused_before_any_call(rig: OjRig) -> None:
    """[if] OJ can replace a note without the rev it read [then] a save made meanwhile is overwritten, [else stop]."""
    scope = _playlist_scope()
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("set_notes_write", {"scope": scope, "body_md": "x"})
    assert caught.value.code == "invalid_arguments"
    assert rig.run_tool("set_notes_read", {"scope": scope}) == {"scope": scope, "body_md": "", "rev": 0}


def test_an_unsaved_scope_reads_as_empty_not_an_error(rig: OjRig) -> None:
    """[if] reading a scope with no note fails [then] OJ thinks Set notes are not reachable, [else stop]."""
    scope = _playlist_scope()
    assert rig.run_tool("set_notes_read", {"scope": scope}) == {"scope": scope, "body_md": "", "rev": 0}


def test_a_bad_scope_is_refused_before_any_call(rig: OjRig) -> None:
    """[if] a made-up scope reaches the engine [then] OJ may write notes nowhere visible, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("set_notes_write", {"scope": "/playlists/abc/notes", "body_md": "x"})
    assert caught.value.code == "invalid_arguments"


def test_reading_is_free_and_writing_follows_the_library_tick() -> None:
    """[if] writing a set note is unplaced or reads as a read [then] it asks forever or never, [else stop]."""
    gates = {spec.name: spec.gate for spec in TOOLS}
    assert gates == {"set_notes_read": "read", "set_notes_write": "confirm"}
    assert am.group_of_tool("set_notes_write") == "library"


def test_the_write_tool_teaches_the_track_link_form() -> None:
    """[if] OJ writes track names as plain text [then] the set note's tracks cannot be clicked or loaded, [else stop]."""
    spec = next(spec for spec in TOOLS if spec.name == "set_notes_write")
    assert "[[track:STABLE_ID|Artist - Title]]" in spec.description


def test_the_write_tool_declares_base_rev() -> None:
    """[if] the write tool hides base_rev [then] OJ cannot replace at the rev it read, [else stop]."""
    spec = next(spec for spec in TOOLS if spec.name == "set_notes_write")
    assert "base_rev" in spec.parameters["properties"]
    assert "set_notes_read" in spec.description
