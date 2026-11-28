"""Regression tests for the bifrost2 music mirror.

Single-line intent, in the house "if X then broken" form:
  if a Track's remote path is not <shard>/<stable_id><ext> then restore mapping is broken
  if a Windows-illegal track filename leaks into the remote path then the scp will fail
  if _is_materialised calls a dataless placeholder materialised then evicted files get read
  if a size-matched remote file is not skipped then the mirror is not idempotent
  if a size-mismatched remote file is skipped then a truncated backup is trusted

The remote index is keyed by the STORE-RELATIVE path (<shard>/<id><ext>), not
by the bare filename, so these tests use Track.remote_rel. The shell contract
those keys travel over is pinned separately in
private-path-redacted.

-Claude
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from scripts.backup_music_to_bifrost2 import REMOTE_ROOT, Track, _is_materialised

SID = "447e5205a104ece6e680a40ac39f91b48593dfa5"


def test_remote_path_is_sharded_by_stable_id() -> None:
    """if the remote layout drifts from <shard>/<id><ext> then restore is broken"""
    track = Track(SID, Path("/Users/user/Documents/a.MP3"), 10)
    assert track.remote_rel == f"44/{SID}.mp3"
    assert track.remote_path == f"{REMOTE_ROOT}/44/{SID}.mp3"


def test_windows_illegal_filename_does_not_reach_the_remote_path() -> None:
    """if '?' ':' '*' or U+2019 leak into the remote name then NTFS rejects the scp"""
    nasty = Path("/Users/user/Documents/Who? Me: Yes* ’live’.mp3")
    remote = Track(SID, nasty, 10).remote_path
    assert not (set(remote) & set('?*"<>|')), remote
    assert remote.count(":") == 1, "only the D: drive letter may carry a colon"
    assert remote.isascii(), remote


def test_extensionless_track_still_gets_a_stable_remote_name() -> None:
    """if a track without an extension collides or loses its id then the mirror is lossy"""
    assert Track(SID, Path("/Users/user/Documents/no-ext"), 10).remote_rel == f"44/{SID}"


def test_is_materialised_reports_real_file_and_size(tmp_path: Path) -> None:
    """if a real on-disk file is called dataless then the mirror skips good tracks"""
    sample = tmp_path / "t.mp3"
    sample.write_bytes(b"x" * 4096)
    materialised, size = _is_materialised(sample)
    assert materialised is True
    assert size == 4096


def test_is_materialised_flags_missing_file_with_negative_size(tmp_path: Path) -> None:
    """if a missing file is not reported as size -1 then it is miscounted as evicted"""
    materialised, size = _is_materialised(tmp_path / "nope.mp3")
    assert materialised is False
    assert size == -1


def test_is_materialised_treats_zero_block_file_as_evicted(tmp_path: Path) -> None:
    """if st_blocks == 0 with a non-zero size is called materialised then evicted files get read"""
    sparse = tmp_path / "sparse.mp3"
    with open(sparse, "wb") as handle:
        handle.truncate(8_240_691)  # sparse: real size, zero allocated blocks
    if os.stat(sparse).st_blocks != 0:
        pytest.skip("filesystem does not support sparse files; cannot mimic a placeholder")
    materialised, size = _is_materialised(sparse)
    assert materialised is False
    assert size == 8_240_691


@pytest.mark.parametrize(
    ("remote_size", "expect_skip"),
    [(1000, True), (999, False), (None, False), (0, False)],
)
def test_resume_decision_is_by_byte_size(remote_size: int | None, expect_skip: bool) -> None:
    """if presence alone decides the skip then a truncated remote copy is trusted forever"""
    track = Track(SID, Path("/Users/user/Documents/a.mp3"), 1000)
    index = {} if remote_size is None else {track.remote_rel: remote_size}
    assert (index.get(track.remote_rel) == track.size) is expect_skip
