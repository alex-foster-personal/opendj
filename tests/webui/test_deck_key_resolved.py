"""DECK-KEY-01: the deck loads exactly the key the library row shows.

"Viva - The cut" (Thu 5 Nov 2026): 12 of 53 tracks showed a key in the library
(11 from Mixed In Key's tag, 1 dimmed "4A?" guess) and a blank "--" on the deck.
The deck loads through ``GET /tracks/{id}``, which resolved the key apart from
the row; both now go through ``key_chain_for_track``.

[if] a deck loads a MIK or guessed key [then] it matches the library row, [else stop].

Regression lines:
  if a MIK-only key loads onto the deck as blank or with another key_source then broken
  if a guess-only key does not reach the deck as key_guess with key null then broken
  if the deck's key_source differs from the row's for an unselected own lane then broken
  if GET /tracks/{id} stops using the shared resolver then the two can drift again

-Claude
"""

from __future__ import annotations

import base64
import inspect
import json
from pathlib import Path

import pytest

from apps.analysis import selection
from apps.analysis.backends import own_key
from apps.analysis.store import upsert_record
from apps.analysis_key import canon, flags, profiles, segments
from apps.shared import id3v2
from apps.webui.server import mik_tag_cache
from apps.webui.server.backend import Provenance, Track
from apps.webui.server.rb_vendor_pkg import track_rows
from apps.webui.server.routes import tracks as tracks_route

pytestmark = pytest.mark.requirement("DECK-KEY-01")

KEY_FIELDS = ("key", "key_source", "key_guess", "key_guess_confidence")
DECLINED = Provenance(
    value=None,
    source="own_key",
    confidence=None,
    modified_at="2026-11-05T00:00:00Z",
    status="failed",
    reason="no_tonal_center: ambiguous_margin",
)


def _mik_mp3(path: Path, key: str) -> Path:
    tag = id3v2.Id3Tag(version=4)
    tag.set_geob("Key", base64.b64encode(json.dumps({"key": key, "source": "mixedinkey"}).encode()))
    path.write_bytes(id3v2.render(tag, padding=0) + b"\xff\xfb\x90\x00" * 8)
    return path


def _plain_mp3(path: Path) -> Path:
    path.write_bytes(b"\xff\xfb\x90\x00" * 8)
    return path


def _seed_guess(state_db: Path, sid: str) -> None:
    """A declined own key record holding its best candidate (A minor, "8A?")."""
    estimate = profiles.KeyEstimate(key=canon.Key(9, True), confidence=0.6, margin=0.0)
    upsert_record(
        own_key.record_from_estimate(
            stable_id=sid,
            estimate=estimate,
            flag=flags.evaluate_tonal_center(estimate),
            duration_s=32.0,
            sample_rate=44100,
            decode_fingerprint="1f" * 32,
            segments_block=segments.missing_block(segments.REASON_NO_DOWNBEATS).to_payload(),
        ),
        db_path=state_db,
    )


def _row_and_deck(tmp_path: Path, track: Track) -> tuple[dict, dict]:
    mik_tag_cache._memo.clear()
    selection.reset_toggles()
    state = tmp_path / "state" / "state.db"
    state.parent.mkdir(exist_ok=True)
    row = track_rows.build_track_rows([track], data_dir=tmp_path, state_db_path=state)[0]
    mik = mik_tag_cache.mik_values(state, {track.stable_id: track.file_path}, read_missing=True).get(track.stable_id)
    deck = tracks_route.deck_key_fields(track, has_rb_mapping=False, state_db_path=state, mik=mik)
    return {name: row.get(name) for name in KEY_FIELDS}, deck


def test_a_mik_only_key_reaches_the_deck(tmp_path: Path) -> None:
    song = _mik_mp3(tmp_path / "scherzo.mp3", "4A")
    track = Track(stable_id="a" * 40, title="Scherzo", file_path=str(song), provenance={"key": DECLINED})
    row, deck = _row_and_deck(tmp_path, track)
    assert row["key"] == "4A" and row["key_source"] == "mik_tag", row
    assert deck == row, "if a MIK-only key loads onto the deck as blank or with another key_source then broken"


def test_a_guess_only_key_reaches_the_deck_as_a_guess(tmp_path: Path) -> None:
    sid = "b" * 40
    (tmp_path / "state").mkdir()
    _seed_guess(tmp_path / "state" / "state.db", sid)
    track = Track(
        stable_id=sid,
        title="When It Kicks",
        file_path=str(_plain_mp3(tmp_path / "k.mp3")),
        provenance={"key": DECLINED},
    )
    row, deck = _row_and_deck(tmp_path, track)
    assert (row["key"], row["key_guess"], row["key_source"]) == (None, "8A", "guess"), row
    assert deck == row, "if a guess-only key does not reach the deck as key_guess with key null then broken"


def test_an_unselected_own_lane_has_the_row_key_source(tmp_path: Path) -> None:
    lane = Provenance(
        value="6A",
        source="own_key",
        confidence=0.9,
        modified_at="2026-11-05T00:00:00Z",
        status="available-not-selected",
        reason="rekordbox key selected",
    )
    track = Track(
        stable_id="c" * 40,
        title="Make a Livin'",
        key="6A",
        file_path=str(_plain_mp3(tmp_path / "m.mp3")),
        provenance={"key": lane},
    )
    row, deck = _row_and_deck(tmp_path, track)
    assert row["key"] == "6A", row
    assert deck == row, "if the deck's key_source differs from the row's for an unselected own lane then broken"


def test_get_track_serves_the_shared_resolver() -> None:
    body = inspect.getsource(tracks_route.get_track)
    assert "deck_key_fields(" in body, (
        "if GET /tracks/{id} stops using the shared resolver then the two can drift again"
    )
    assert "key_chain_for_track(" in inspect.getsource(tracks_route.deck_key_fields)
