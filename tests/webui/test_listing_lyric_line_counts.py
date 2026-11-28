"""VOCALS-FILTER-01: listing rows carry ``lyrics.n_lines`` wherever lyrics are cached.

the maintainer, Tue 6 Oct 2026: "filtering by vocals shows very few songs on all tracks -
check for bug". The verdict table only fills ``n_lines`` after word alignment,
so 1,208 tracks with fetched lyrics had a null count and the browser's Vocals
filter could not see them. ``build_track_rows`` now fills the count from the
lyric-search index, which the real reconcile batch builds from the cache here.

- if a verdict row with a null n_lines stays null while its lyrics are cached
  then the Vocals filter misses the track -- broken
- if a cached count overrides the aligned verdict count then two surfaces
  disagree on the same track -- broken
- if a track with cached lyrics but no verdict row gets anything but an
  honest 'unknown' verdict then the listing claims a judgement nobody made -- broken
- if an ASR transcript of only hallucinations counts its lines then a silent
  intro reads as vocals -- broken
- if a track with no cache entry and no verdict gains a summary then
  'no data yet' disappears -- broken
- if the library index opens a lyrics file per row then LIBM-172's cold-index
  budget is gone (tests/webui/test_track_index_lazy_assets.py) -- broken
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.adapters.rekordbox import config as rb_config
from apps.lyrics import cache as lyrics_cache
from apps.lyrics import store
from apps.lyrics.asr_hallucination import ASR_SOURCE
from apps.lyrics.karaoke_cache import PIPELINE_VERSION
from apps.lyrics.search_index import index_batch
from apps.shared.state import db as state_db
from apps.shared.state.events import FakeEventBus
from apps.shared.state.writer import StateWriter
from apps.webui.server.backend import Track
from apps.webui.server.rb_vendor_pkg import track_rows

ALIGNED = "vf-aligned"
FETCHED = "vf-fetched"
UNJUDGED = "vf-unjudged"
HALLUCINATED = "vf-hallucinated"
NOTHING = "vf-nothing"


def _seed(writer: StateWriter, stable_id: str) -> None:
    writer.upsert_track(
        stable_id=stable_id,
        stable_id_tier="inferred",
        title=stable_id,
        artists=["Someone"],
        album=None,
        isrc=None,
        duration_ms=200_000,
        file_path=f"/music/{stable_id}.mp3",
    )


def _verdict(conn: object, stable_id: str, n_lines: int | None) -> None:
    store.upsert_verdict(
        conn,  # type: ignore[arg-type]
        stable_id=stable_id,
        verdict="vocal",
        coverage_pct=70.0,
        source="stem-coverage:test",
        language_iso3=None,
        n_words=None,
        n_lines=n_lines,
        pct_witness_red=None,
        pipeline_version=PIPELINE_VERSION,
        words_content_hash=None,
        computed_at="2026-10-06T00:00:00.000000+00:00",
        resurrect=False,
    )


def _cache(data_dir: Path, stable_id: str, source: str, texts: list[str]) -> None:
    lines = tuple(lyrics_cache.LyricLine(start_ms=1000 * i, text=t) for i, t in enumerate(texts))
    lyrics_cache.write(
        lyrics_cache.cache_dir(data_dir) / f"{stable_id}.json",
        lyrics_cache.Lyrics(stable_id=stable_id, source=source, lines=lines),
    )


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "data"
    path = data / "state" / "state.db"
    conn = state_db.open_rw(path)
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test")
    try:
        for sid in (ALIGNED, FETCHED, UNJUDGED, HALLUCINATED, NOTHING):
            _seed(writer, sid)
        _verdict(conn, ALIGNED, 31)
        _verdict(conn, FETCHED, None)
    finally:
        writer.close()
        conn.close()
    monkeypatch.setattr(rb_config, "STATE_DB", path)
    sung = [f"line {i} of a real verse" for i in range(12)]
    _cache(data, ALIGNED, "lrclib get", sung)
    _cache(data, FETCHED, "lrclib get", sung)
    _cache(data, UNJUDGED, "lrclib get", sung[:9])
    _cache(data, HALLUCINATED, ASR_SOURCE, ["Thank you.", "Thank you.", "Thank you."])
    index_batch(data, max_docs=100)
    return data


def _lyrics_by_id(data_dir: Path) -> dict[str, object]:
    tracks = [Track(stable_id=s, title=s) for s in (ALIGNED, FETCHED, UNJUDGED, HALLUCINATED, NOTHING)]
    return {r["stable_id"]: r["lyrics"] for r in track_rows.build_track_rows(tracks, data_dir=data_dir)}


def test_a_verdict_without_a_count_takes_the_cached_line_count(data_dir: Path) -> None:
    lyrics = _lyrics_by_id(data_dir)
    assert lyrics[FETCHED]["n_lines"] == 12  # type: ignore[index]
    assert lyrics[FETCHED]["effective"] == "vocal"  # type: ignore[index]


def test_the_aligned_count_wins_over_the_cache(data_dir: Path) -> None:
    assert _lyrics_by_id(data_dir)[ALIGNED]["n_lines"] == 31  # type: ignore[index]


def test_cached_lyrics_without_a_verdict_read_as_unknown_with_lines(data_dir: Path) -> None:
    summary = _lyrics_by_id(data_dir)[UNJUDGED]
    assert summary == {
        "verdict": "unknown",
        "effective": "unknown",
        "n_words": None,
        "n_lines": 9,
        "has_words": False,
        "pct_witness_red": None,
        "source": None,
        "language_iso3": None,
        "override": None,
    }


def test_hallucination_only_asr_and_absent_lyrics_stay_absent(data_dir: Path) -> None:
    lyrics = _lyrics_by_id(data_dir)
    assert lyrics[HALLUCINATED] is None
    assert lyrics[NOTHING] is None


def test_mutation_without_the_cache_fill_the_fetched_track_has_no_count(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: the pre-fix listing (no index read) leaves FETCHED at null."""
    monkeypatch.setattr(track_rows, "bulk_indexed_line_counts", lambda _d, _ids: {})
    lyrics = _lyrics_by_id(data_dir)
    assert lyrics[FETCHED]["n_lines"] is None  # type: ignore[index]
    assert lyrics[UNJUDGED] is None


def test_no_index_yet_means_no_counts(data_dir: Path) -> None:
    """A library whose lyric index was never built lists exactly as before."""
    (data_dir / "state" / "lyrics-index.db").unlink()
    lyrics = _lyrics_by_id(data_dir)
    assert lyrics[FETCHED]["n_lines"] is None  # type: ignore[index]
    assert lyrics[UNJUDGED] is None
