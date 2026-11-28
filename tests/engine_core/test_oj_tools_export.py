"""OJ's export tools against a real engine on loopback over a seeded library and a seeded recorded set.

``oj_rig`` leaves ``app.state.sets_root`` unset, so the sets routes would read the global ``SETS_DIR`` and its
``sets.db``. Every rig here builds the app with ``sets_root`` pointed at a temp dir, seeded through ``write_manifest``
and ``SetsState`` (the recorder's own writers), and never reads the real one.

[if] an export tool floods the model or reads the wrong store [then] OJ pastes a wrong or partial list as whole, [else stop].
"""

from __future__ import annotations

import asyncio
import functools
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure
from apps.engine_core.assistant.api import get_agent_tools
from apps.engine_core.assistant.oj_tools.export import MAX_TEXT_CHARS, MAX_TRACKLIST_ROWS, TRACKLIST_FIELDS
from apps.sets.manifest import Manifest, write_manifest
from apps.sets.state import Event, SetsState
from apps.webui.server.app import create_app
from tests.engine_core import oj_tool_rig
from tests.engine_core.oj_tool_rig import SEED_TRACKS, OjRig, SeedTrack

SET_ID = "2026-11-12T21-00-00"
LONG_SET_ID = "2026-11-13T21-00-00"
#: Enough long-titled tracks that their text export runs past MAX_TEXT_CHARS.
BULK_TRACKS: tuple[SeedTrack, ...] = tuple(
    SeedTrack(f"oj-bulk-{n:03d}", f"Bulk Track {n:03d} {'x' * 60}", "Bulk Artist", bpm=120.0) for n in range(200)
)


def _seed_set(root: Path, session_id: str, plays: list[tuple[str, str, str]]) -> None:
    """A finished recorded set whose track_loaded events are ``plays`` of (stable_id, title, artist), in order."""
    session_dir = root / session_id
    session_dir.mkdir(parents=True)
    started_at = f"{session_id[:10]}T21:00:00+00:00"
    ended_at = f"{session_id[:10]}T23:00:00+00:00"
    write_manifest(
        session_dir,
        Manifest(session_id=session_id, started_at=started_at, ended_at=ended_at, capture_device="BlackHole 2ch"),
    )
    store = SetsState(db_path=root / "sets.db")
    store.open_session(session_id, capture_device="BlackHole 2ch", started_at=started_at)
    store.end_session(session_id, ended_at=ended_at)
    for index, (stable_id, title, artist) in enumerate(plays):
        store.record_event(
            Event(
                session_id=session_id,
                timestamp_s=float(index * 60),
                wall_clock=started_at,
                action="track_loaded",
                source="opendj_decks",
                deck="1",
                track_stable_id=stable_id,
                value={"title": title, "artist": artist},
            )
        )


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    root = tmp_path_factory.mktemp("oj-export")
    sets_root = root / "sets"
    _seed_set(
        sets_root,
        SET_ID,
        [
            ("oj-001", "Night Drive", "Tamsin Quell"),
            ("oj-001", "Night Drive", "Tamsin Quell"),
            ("oj-002", "Night Shift", "Oxide Lane"),
        ],
    )
    _seed_set(
        sets_root,
        LONG_SET_ID,
        [(f"oj-bulk-{n:03d}", f"Bulk {n}", "Bulk Artist") for n in range(MAX_TRACKLIST_ROWS + 5)],
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(oj_tool_rig, "create_app", functools.partial(create_app, sets_root=sets_root))
        with oj_tool_rig.oj_rig(root, tracks=SEED_TRACKS + BULK_TRACKS) as running:
            yield running


def _playlist(rig: OjRig, stable_ids: list[str]) -> str:
    """A fresh playlist holding ``stable_ids`` in that order, made through the engine's own routes."""
    created = httpx.post(
        f"{rig.base_url}/api/v1/playlists", json={"name": f"OJ export {uuid.uuid4().hex[:6]}"}, timeout=15.0
    )
    created.raise_for_status()
    playlist_id = created.json()["playlist_id"]
    added = httpx.post(
        f"{rig.base_url}/api/v1/playlists/{playlist_id}/items:add", json={"stable_ids": stable_ids}, timeout=15.0
    )
    added.raise_for_status()
    return playlist_id


def test_two_track_playlist_exports_both_lines_in_order(rig: OjRig) -> None:
    """[if] a seeded playlist has two tracks [then] playlist_export_text returns both lines in playlist order, [else stop]."""
    playlist_id = _playlist(rig, ["oj-003", "oj-001"])
    result = rig.run_tool("playlist_export_text", {"playlist_id": playlist_id})
    lines = result["text"].splitlines()
    assert lines[0].split("\t") == ["#", "Title", "Artist", "BPM", "Key", "Time"]
    assert [line.split("\t")[:3] for line in lines[1:]] == [
        ["1", "Morning Glass", "Tamsin Quell"],
        ["2", "Night Drive", "Tamsin Quell"],
    ]
    assert (result["tracks"], result["truncated"], result["playlist_id"]) == (2, False, playlist_id)


def test_long_playlist_text_is_cut_at_a_whole_row_and_marked_truncated(rig: OjRig) -> None:
    """[if] a playlist's text runs past the cap [then] the answer is cut at a whole row and says truncated, [else stop]."""
    result = rig.run_tool(
        "playlist_export_text", {"playlist_id": _playlist(rig, [track.stable_id for track in BULK_TRACKS])}
    )
    assert result["truncated"] is True
    assert len(result["text"]) <= MAX_TEXT_CHARS < result["total_chars"]
    assert result["text"].endswith("\n")
    assert result["tracks"] == len(BULK_TRACKS)


def test_unknown_playlist_fails_engine_error_naming_404(rig: OjRig) -> None:
    """[if] the playlist id is unknown [then] playlist_export_text fails engine_error naming 404, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("playlist_export_text", {"playlist_id": "no-such-playlist"})
    assert caught.value.code == "engine_error"
    assert "404" in caught.value.message


def test_set_tracklist_answers_kept_plays_trimmed_in_order(rig: OjRig) -> None:
    """[if] a recorded set loaded one track twice then another [then] set_tracklist lists two trimmed rows in order, [else stop]."""
    result = rig.run_tool("set_tracklist", {"session_id": SET_ID})
    assert set(result) == {"session_id", "started_at", "ended_at", "tracklist", "total", "truncated"}
    assert all(tuple(row) == TRACKLIST_FIELDS for row in result["tracklist"])
    assert [(row["stable_id"], row["title"], row["artist"]) for row in result["tracklist"]] == [
        ("oj-001", "Night Drive", "Tamsin Quell"),
        ("oj-002", "Night Shift", "Oxide Lane"),
    ]
    assert (result["session_id"], result["total"], result["truncated"]) == (SET_ID, 2, False)


def test_long_set_tracklist_is_capped_and_marked_truncated(rig: OjRig) -> None:
    """[if] a recorded set has more plays than the cap [then] set_tracklist returns the cap and says truncated, [else stop]."""
    result = rig.run_tool("set_tracklist", {"session_id": LONG_SET_ID})
    assert len(result["tracklist"]) == MAX_TRACKLIST_ROWS
    assert (result["total"], result["truncated"]) == (MAX_TRACKLIST_ROWS + 5, True)


def test_unknown_session_fails_engine_error_naming_404(rig: OjRig) -> None:
    """[if] the session id is unknown [then] set_tracklist fails engine_error naming 404, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("set_tracklist", {"session_id": "2026-01-01T00-00-00"})
    assert caught.value.code == "engine_error"
    assert "404" in caught.value.message


@pytest.mark.parametrize(("name", "args"), [("playlist_export_text", {}), ("set_tracklist", {"session_id": " "})])
def test_missing_id_fails_invalid_arguments_before_any_request(name: str, args: dict[str, object]) -> None:
    """[if] the id argument is missing or blank [then] the tool fails invalid_arguments, never engine_unreachable, [else stop]."""
    spec = {tool.name: tool for tool in get_agent_tools()}[name]
    with pytest.raises(ToolFailure) as caught:
        asyncio.run(spec.run(ToolContext(base_url="http://127.0.0.1:9", audible=False), args))
    assert caught.value.code == "invalid_arguments"


def test_the_agent_route_lists_both_export_tools_with_gate_read() -> None:
    """[if] the tools are listed [then] playlist_export_text and set_tracklist both have gate read, [else stop]."""
    gates = {tool.name: tool.gate for tool in get_agent_tools()}
    assert (gates["playlist_export_text"], gates["set_tracklist"]) == ("read", "read")
