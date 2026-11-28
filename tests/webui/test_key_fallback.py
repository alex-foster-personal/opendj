"""KEY-FALLBACK-01: our analysis -> rekordbox / library -> Mixed In Key tag -> guess.

Regression lines:
  if MIK's GEOB Key / BeatGrid frames do not yield key and BPM then broken
  if a file with no MIK frames yields any value then broken
  if a failed own key does not fall back to the MIK tag then broken
  if a MIK value overrides our own ok key or BPM then broken
  if a guess is served as ``key`` (it must stay in key_guess) then broken
  if the library index reads a file it has not seen through a playlist row then broken

-Claude
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

from apps.shared import id3v2
from apps.shared.mik_tags import MikTagValues, read_mik_values
from apps.webui.server import mik_tag_cache
from apps.webui.server.rb_vendor_pkg.track_rows import key_bpm_chain


def _mik_mp3(path: Path, *, key: str | None, tempo: float | None) -> Path:
    tag = id3v2.Id3Tag(version=4)
    if key is not None:
        tag.set_geob("Key", base64.b64encode(json.dumps({"key": key, "source": "mixedinkey"}).encode()))
    if tempo is not None:
        tag.set_geob(
            "BeatGrid", base64.b64encode(json.dumps({"tempo": tempo, "beats": [1.0], "source": "mixedinkey"}).encode())
        )
    path.write_bytes(id3v2.render(tag, padding=0) + b"\xff\xfb\x90\x00" * 8)
    return path


def test_mik_geob_frames_give_key_and_bpm(tmp_path: Path) -> None:
    assert read_mik_values(_mik_mp3(tmp_path / "a.mp3", key="9A", tempo=123.997)) == MikTagValues("9A", 124.0)
    assert read_mik_values(_mik_mp3(tmp_path / "b.mp3", key=None, tempo=None)) == MikTagValues(None, None)
    assert read_mik_values(_mik_mp3(tmp_path / "c.mp3", key="H#", tempo=None)).key is None


def test_the_chain_order() -> None:
    mik = MikTagValues("9A", 124.0)
    failed = key_bpm_chain(
        own_key=None, own_key_from_lane=False, own_bpm=None, has_rb_mapping=False, mik=mik, guess=("8A", 0.4)
    )
    assert (failed["key"], failed["key_source"], failed["bpm"], failed["bpm_source"]) == (
        "9A",
        "mik_tag",
        124.0,
        "mik_tag",
    )
    assert failed["key_guess"] is None, "if a MIK key and a guess are both served then broken"
    own = key_bpm_chain(own_key="5A", own_key_from_lane=True, own_bpm=128.0, has_rb_mapping=False, mik=mik, guess=None)
    assert (own["key"], own["key_source"], own["bpm"]) == ("5A", "own", 128.0)
    assert "bpm_source" not in own, "if MIK relabels our own BPM then broken"
    guess = key_bpm_chain(
        own_key=None, own_key_from_lane=False, own_bpm=None, has_rb_mapping=True, mik=None, guess=("8A", 0.4)
    )
    assert (guess["key"], guess["key_guess"], guess["key_source"]) == (None, "8A", "guess")


def test_the_index_never_reads_an_unseen_file(tmp_path: Path) -> None:
    db = tmp_path / "state" / "state.db"
    song = _mik_mp3(tmp_path / "s.mp3", key="4A", tempo=95.5)
    assert mik_tag_cache.mik_values(db, {"s": str(song)}, read_missing=False) == {}
    assert mik_tag_cache.mik_values(db, {"s": str(song)}, read_missing=True)["s"] == MikTagValues("4A", 95.5)
    mik_tag_cache._memo.clear()  # a fresh process reads the sidecar
    assert mik_tag_cache.mik_values(db, {"s": str(song)}, read_missing=False)["s"] == MikTagValues("4A", 95.5)
