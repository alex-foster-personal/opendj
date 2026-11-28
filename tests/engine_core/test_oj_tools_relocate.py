"""OJ's relocate_candidates and relocate_apply against a real engine on loopback (oj_tool_rig).

[if] relocate_apply adopts an unlisted path or skips its own checks [then] OJ points tracks at the wrong file, [else stop].
"""

from __future__ import annotations

import sqlite3
import wave
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from apps.adapters.rekordbox import config as rb_config
from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.api import get_agent_tools
from apps.shared import paths as shared_paths
from tests.engine_core.oj_tool_rig import OjRig, SeedTrack, oj_rig

# The apply route is behind the rekordbox writeback gate even for a state-only write, so this
# module opts in; every rekordbox and data path below points at the rig's temp dir.
pytestmark = pytest.mark.rekordbox_writeback

TRACK_SECONDS = 2.0
#: One track per test that reads or writes, so module-scoped tests never see each other's writes.
TRACKS: tuple[SeedTrack, ...] = (
    SeedTrack("oj-101", "Vanished", "Tamsin Quell", duration_ms=2000),
    SeedTrack("oj-102", "Faded", "Oxide Lane", duration_ms=2000),
    SeedTrack("oj-103", "Longer", "Oxide Lane", duration_ms=2000),
)
#: Each track's dead recorded file name, and the length of the file waiting under the music root.
FILES: dict[str, tuple[str, float]] = {
    "oj-101": ("vanished.wav", TRACK_SECONDS),
    "oj-102": ("faded.wav", TRACK_SECONDS),
    "oj-103": ("longer.wav", 2 * TRACK_SECONDS),
}


@dataclass(frozen=True)
class Relocate:
    rig: OjRig
    db: Path
    music: Path
    gone: Path


def _write_wav(path: Path, seconds: float) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(1)
        out.setframerate(8000)
        out.writeframes(b"\x80" * int(8000 * seconds))


def _file_path(db: Path, stable_id: str) -> str | None:
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT file_path FROM tracks WHERE stable_id = ?", (stable_id,)).fetchone()[0]


@pytest.fixture(scope="module")
def setup(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Relocate]:
    # The route reads rekordbox's config STATE_DB (not the rig's state_db_path), walks
    # paths.MUSIC_ROOTS, reads the dedup DB and could back up the live master.db under
    # DATA_DIR: every one points inside this temp dir, never at the machine's own library.
    root = tmp_path_factory.mktemp("oj-relocate")
    music, gone = root / "music", root / "gone"
    music.mkdir()
    for name, seconds in FILES.values():
        _write_wav(music / name, seconds)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(rb_config, "STATE_DB", root / "state.db")
        patch.setattr(rb_config, "MASTER_PLAIN_DB", root / "no-master.db")
        patch.setattr(shared_paths, "MUSIC_ROOTS", [music])
        patch.setattr(shared_paths, "DEDUP_FALLBACK_DB", root / "no-dedup.sqlite")
        patch.setattr(shared_paths, "REKORDBOX_LIVE_DB", root / "no-live-master.db")
        patch.setattr(shared_paths, "DATA_DIR", root / "data")
        with oj_rig(root, tracks=TRACKS) as running:
            with sqlite3.connect(root / "state.db") as conn:
                for stable_id, (name, _) in FILES.items():
                    conn.execute("UPDATE tracks SET file_path = ? WHERE stable_id = ?", (str(gone / name), stable_id))
            yield Relocate(rig=running, db=root / "state.db", music=music.resolve(), gone=gone)


def test_a_missing_file_with_one_match_is_listed(setup: Relocate) -> None:
    """[if] a seeded track's file is missing and one candidate exists [then] relocate_candidates lists it, [else stop]."""
    result = setup.rig.run_tool("relocate_candidates", {"stable_id": "oj-102"})
    assert result["original_path"] == str(setup.gone / "faded.wav")
    assert str(setup.music / "faded.wav") in [row["path"] for row in result["candidates"]]
    assert all(set(row) == {"path", "confidence", "signals", "triple_validated"} for row in result["candidates"])


def test_relocating_to_the_candidate_points_the_track_at_it(setup: Relocate) -> None:
    """[if] OJ relocates a track to its listed candidate [then] the track now points at the new path, [else stop]."""
    new_path = str(setup.music / "vanished.wav")
    result = setup.rig.run_tool("relocate_apply", {"stable_id": "oj-101", "new_path": new_path})
    assert (result["target"], result["new_path"]) == ("state", new_path)
    assert _file_path(setup.db, "oj-101") == new_path


def test_a_path_that_is_not_a_candidate_fails_and_writes_nothing(setup: Relocate) -> None:
    """[if] new_path is not a listed candidate [then] the tool fails invalid_arguments and nothing is written, [else stop]."""
    before = setup.rig.run_tool("track_get", {"stable_id": "oj-102"})["etag"]
    with pytest.raises(ToolFailure) as caught:
        setup.rig.run_tool("relocate_apply", {"stable_id": "oj-102", "new_path": str(setup.music / "longer.wav")})
    assert caught.value.code == "invalid_arguments"
    assert _file_path(setup.db, "oj-102") == str(setup.gone / "faded.wav")
    assert setup.rig.run_tool("track_get", {"stable_id": "oj-102"})["etag"] == before


def test_a_candidate_of_another_length_is_refused_by_the_engine(setup: Relocate) -> None:
    """[if] the listed candidate is twice the track's length [then] apply fails engine_error 409 and writes nothing, [else stop]."""
    new_path = str(setup.music / "longer.wav")
    listed = setup.rig.run_tool("relocate_candidates", {"stable_id": "oj-103"})["candidates"]
    assert new_path in [row["path"] for row in listed]
    with pytest.raises(ToolFailure) as caught:
        setup.rig.run_tool("relocate_apply", {"stable_id": "oj-103", "new_path": new_path})
    assert caught.value.code == "engine_error"
    assert "-> 409" in caught.value.message and "RELOCATE_DIFFERENT_RECORDING" in caught.value.message
    assert _file_path(setup.db, "oj-103") == str(setup.gone / "longer.wav")


@pytest.mark.parametrize("args", [{}, {"stable_id": "oj-101"}, {"stable_id": "oj-101", "new_path": " "}])
def test_apply_without_a_track_or_path_fails_before_any_request(args: dict[str, object]) -> None:
    """[if] relocate_apply gets no stable_id or a blank new_path [then] it fails invalid_arguments with no engine, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        OjRig(base_url="http://127.0.0.1:9").run_tool("relocate_apply", args)
    assert caught.value.code == "invalid_arguments"


def test_apply_is_gated_confirm_and_candidates_is_read() -> None:
    """[if] relocate_apply is not gated confirm [then] OJ repoints a track without the user's approval, [else stop]."""
    gates = {tool.name: tool.gate for tool in get_agent_tools()}
    assert (gates["relocate_apply"], gates["relocate_candidates"]) == ("confirm", "read")


def test_rig_paths_are_isolated(setup: Relocate) -> None:
    """[if] the rig left rekordbox or music paths on the real machine [then] these tests touch the user's library, [else stop]."""
    for path in (rb_config.STATE_DB, shared_paths.REKORDBOX_LIVE_DB, shared_paths.DATA_DIR, *shared_paths.MUSIC_ROOTS):
        assert "oj-relocate" in str(path)
