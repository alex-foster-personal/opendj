"""Regression tests for apps/lyrics/jamendo.py (needs the pulled dataset; skips if absent).

- if load_songs does not return exactly 79 songs with the published language split then broken
- if any word onset is negative or non-finite then broken
- if any song has zero words or zero line-final words then broken
"""

from __future__ import annotations

import math
from collections import Counter

import pytest

from apps.lyrics.jamendo import DEFAULT_DATASET_DIR, load_songs

pytestmark = pytest.mark.skipif(
    not (DEFAULT_DATASET_DIR / "JamendoLyrics.csv").is_file(),
    reason="JamendoLyrics dataset not pulled -- run `uv run scripts/pull_jamendolyrics.py`",
)


@pytest.fixture(scope="module")
def songs():
    return load_songs()


def test_song_count_and_language_split(songs) -> None:
    assert len(songs) == 79, "if song count != 79 then broken"
    by_language = Counter(s.language for s in songs)
    assert by_language == {"English": 20, "German": 20, "Spanish": 20, "French": 19}, (
        "if language split != en20/de20/es20/fr19 then broken"
    )


def test_word_onsets_are_sane(songs) -> None:
    for song in songs:
        assert song.words, f"if {song.name} has zero words then broken"
        for span in song.words:
            assert math.isfinite(span.start_s), f"if {song.name} onset is NaN/inf then broken"
            assert span.start_s >= 0, f"if {song.name} onset is negative then broken"
        assert any(w.line_final for w in song.words), f"if {song.name} has zero line-final words then broken"


def test_audio_resolves_to_real_files(songs) -> None:
    for song in songs:
        assert song.mp3_path.resolve().stat().st_size > 100_000, (
            f"if {song.name} mp3 resolves to <100KB then broken (pointer file?)"
        )
