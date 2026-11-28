"""Real-process same-song import matrix for issue #11307.

[if] two imports share audio identity [then] one live row and equal digests remain, [else stop].
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.cloudsync.e2e.harness import (
    Fleet,
    assert_digest_match,
    copy_audio,
    fleet_fixture,
    live_tracks,
    make_retagged_audio,
    negative_digest_control,
    round_robin,
    seed_track,
)

pytestmark = [
    pytest.mark.requirement("CLOUDSYNC-16738"),
    pytest.mark.slow,
    pytest.mark.skipif(
        os.environ.get("CLOUDSYNC_DOCKER_E2E") != "1",
        reason="real-process CloudSync lane is opt-in",
    ),
]


@pytest.fixture
def fleet(tmp_path: Path) -> Iterator[Fleet]:
    yield from fleet_fixture(tmp_path)


def test_same_song_byte_identical_import(fleet: Fleet, tmp_path: Path) -> None:
    """[if] byte-identical imports use distinct PKs [then] one row survives, [else stop]."""
    source, _ = make_retagged_audio(tmp_path / "same-audio")
    a_path = tmp_path / "a" / "song.mp3"
    b_path = tmp_path / "b" / "song.mp3"
    a_path.parent.mkdir()
    b_path.parent.mkdir()
    content_hash, audio_hash = copy_audio(source, a_path)
    copy_audio(a_path, b_path)
    seed_track(
        fleet.spoke_dirs["a"],
        "same-song-a",
        title="same",
        content_hash=content_hash,
        audio_hash=audio_hash,
    )
    seed_track(
        fleet.spoke_dirs["b"],
        "same-song-b",
        title="same",
        content_hash=content_hash,
        audio_hash=audio_hash,
        stamp="2026-01-01T00:00:01.000000+00:00",
    )
    round_robin(fleet)
    for data_dir in (fleet.hub_dir, *fleet.spoke_dirs.values()):
        rows = live_tracks(data_dir)
        assert set(rows) == {"same-song-b"}
        assert next(iter(rows.values())) == {
            "title": "same",
            "isrc": None,
            "content_hash": content_hash,
            "audio_hash": audio_hash,
        }
    assert_digest_match(fleet)
    negative_digest_control(fleet)


@pytest.mark.parametrize(
    ("with_isrc", "case_id"),
    [(True, "with-isrc"), (False, "without-isrc")],
    ids=("with-isrc", "without-isrc"),
)
def test_same_song_retagged_import(fleet: Fleet, tmp_path: Path, with_isrc: bool, case_id: str) -> None:
    """[if] retagged imports share audio identity [then] later metadata wins, [else stop]."""
    original, retagged = make_retagged_audio(tmp_path / "audio")
    original_file, original_audio = copy_audio(original, tmp_path / "a.mp3")
    retagged_file, retagged_audio = copy_audio(retagged, tmp_path / "b.mp3")
    assert original_file != retagged_file
    assert original_audio == retagged_audio
    isrc = "GBABC1234567" if with_isrc else None
    seed_track(
        fleet.spoke_dirs["a"],
        "retagged-song-a",
        title="old tag",
        content_hash=original_file,
        audio_hash=original_audio,
        isrc=isrc,
    )
    seed_track(
        fleet.spoke_dirs["b"],
        "retagged-song-b",
        title="new tag",
        content_hash=retagged_file,
        audio_hash=retagged_audio,
        isrc=isrc,
        stamp="2026-01-01T00:00:01.000000+00:00",
    )
    round_robin(fleet)
    for data_dir in (fleet.hub_dir, *fleet.spoke_dirs.values()):
        rows = live_tracks(data_dir)
        assert len(rows) == 1, f"{case_id}: expected one live row, got {rows}"
        row = next(iter(rows.values()))
        assert row["title"] == "new tag"
        assert row["isrc"] == isrc
        assert row["content_hash"] == retagged_file
        assert row["audio_hash"] == original_audio
    assert_digest_match(fleet)
    negative_digest_control(fleet)
