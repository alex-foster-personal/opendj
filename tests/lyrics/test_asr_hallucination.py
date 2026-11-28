"""Whisper hallucination filter for ASR line lyrics (LYRICS-12).

[if] an ASR cache is only hallucination lines [then] it serves as no-lyrics, [else stop].
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.cloud import stem_index
from apps.lyrics.asr_hallucination import (
    classify_line,
    filter_asr_lines,
    servable_lyrics,
)
from apps.lyrics.asr_source import AsrLyricsProvider
from apps.lyrics.cache import LyricLine, Lyrics, cache_path, load, write
from apps.lyrics.fetch_verdicts import load_verdict
from apps.lyrics.search_index import index_batch, search_documents
from apps.lyrics.service import LyricsFetchService, Track
from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.routes.ingest_coverage import lyrics_terminal_ids
from apps.webui.server.routes.ingest_job import valid_lyrics_ids
from apps.webui.server.routes.tracks import _lyrics_available_bulk
from apps.webui.server.sqlite_backend import SqliteBackend

from tests.lyrics.lyrics_asr_fixtures import (
    BANNED_CAPTURED_LYRIC_FRAGMENTS,
    CACHE_FIXTURE_NAMES,
    FIXTURES,
    REAL_LIBRARY_STABLE_IDS,
    synthetic_stable_id,
)

pytestmark = pytest.mark.requirement("LYRICS-12")

THANKS_ONLY_NAME = "hallucination_thanks_only_cache.json"
THANKS_ONLY_ID = synthetic_stable_id(THANKS_ONLY_NAME)
# Invented ASR cache (GB-5, #5989): only Whisper fill over an instrumental, no sung line.
THANKS_ONLY = FIXTURES / THANKS_ONLY_NAME

# Synthetic sung lines (not a real song's lyrics) with the Whisper fill the
# silver corpus shows between vocal phrases.
REAL_WITH_FILL = (
    LyricLine(1000, "Thank you."),
    LyricLine(9000, "Walking down the river where the lanterns used to glow"),
    LyricLine(14000, "Every window open and the city breathing slow"),
    LyricLine(20000, "Thank you."),
    LyricLine(26000, "Hold the night a little longer, let the morning wait"),
    LyricLine(32000, "Hold the night a little longer, let the morning wait"),
    LyricLine(40000, "© transcript Orla Venkettle"),
    LyricLine(48000, "Oh, oh, oh."),
)
REAL_WITH_ONE_THANKS = (
    LyricLine(1000, "You carried every promise like a lantern through the rain"),
    LyricLine(6000, "Thank you."),
    LyricLine(11000, "For every quiet morning that you gave me back again"),
)


def _thanks_only_lyrics() -> Lyrics:
    payload = json.loads(THANKS_ONLY.read_text(encoding="utf-8"))
    return Lyrics(
        payload["stable_id"],
        payload["source"],
        tuple(LyricLine(line["start_ms"], line["text"]) for line in payload["lines"]),
    )


def test_thanks_only_cache_is_classified_no_lyrics() -> None:
    """[if] the thanks-only ASR cache is filtered [then] nothing servable remains, [else stop]."""
    result = filter_asr_lines(_thanks_only_lyrics().lines)
    assert result.no_lyrics
    assert result.kept == ()
    assert servable_lyrics(_thanks_only_lyrics()) is None


def test_real_lyrics_keep_every_sung_line() -> None:
    """[if] real ASR lyrics carry repeated fill [then] only the fill is dropped, [else stop]."""
    result = filter_asr_lines(REAL_WITH_FILL)
    assert not result.no_lyrics
    assert [line.text for line in result.kept] == [
        "Walking down the river where the lanterns used to glow",
        "Every window open and the city breathing slow",
        "Hold the night a little longer, let the morning wait",
        "Hold the night a little longer, let the morning wait",
        "Oh, oh, oh.",
    ]
    assert {reason for _, reason in result.dropped} == {"repeated-filler", "signature"}


def test_single_thank_you_among_real_lines_is_kept() -> None:
    """[if] one sung "Thank you." sits among real lines [then] it is kept, [else stop]."""
    result = filter_asr_lines(REAL_WITH_ONE_THANKS)
    assert result.kept == REAL_WITH_ONE_THANKS
    assert result.dropped == ()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (".", "noise"),
        ("♪", "noise"),
        ("Thank you for watching!", "signature"),
        ("Teksting av Nicolai Winther", "signature"),
        ("ご 視 聴 ありがとうございました", "signature"),
        ("Субтитры сделал DimaTorzok", "signature"),
        ("Thank you.", "filler"),
        ("Oh, oh, oh, oh.", "interjection"),
        ("Thank you for the music in my heart tonight", "lyric"),
    ],
)
def test_line_classes(text: str, expected: str) -> None:
    """[if] a line is classified [then] it lands in its documented class, [else stop]."""
    assert classify_line(text) == expected


def test_non_asr_source_passes_through_untouched() -> None:
    """[if] LRCLIB lyrics repeat "Thank you." [then] servable_lyrics leaves them, [else stop]."""
    lyrics = Lyrics("lrc", "lrclib", (LyricLine(0, "Thank you."), LyricLine(5, "Thank you.")))
    assert servable_lyrics(lyrics) is lyrics


@pytest.fixture
def lyrics_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    state_db_path = tmp_path / "state" / "state.db"
    state_db_path.parent.mkdir()
    state_db.open_rw(state_db_path).close()
    monkeypatch.setattr(rb_config, "STATE_DB", state_db_path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent.db")
    app = create_app(
        backend=SqliteBackend(state_db_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        state_db_path=str(state_db_path),
        mount_frontend=False,
    )
    with TestClient(app) as client:
        yield client


def test_route_serves_hallucinated_cache_as_404_without_touching_it(
    lyrics_client: TestClient, tmp_path: Path
) -> None:
    """[if] GET /lyrics hits the thanks-only cache [then] 404, file unchanged, [else stop]."""
    target = cache_path(tmp_path, THANKS_ONLY_ID)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(THANKS_ONLY, target)
    before = target.read_bytes()
    response = lyrics_client.get(f"/api/v1/tracks/{THANKS_ONLY_ID}/lyrics")
    assert response.status_code == 404
    assert "hallucination" in response.json()["detail"]
    assert target.read_bytes() == before


def test_route_serves_real_asr_lines_filtered(lyrics_client: TestClient, tmp_path: Path) -> None:
    """[if] GET /lyrics reads real ASR lyrics [then] only sung lines return, [else stop]."""
    write(cache_path(tmp_path, "real-asr"), Lyrics("real-asr", "asr", REAL_WITH_FILL))
    response = lyrics_client.get("/api/v1/tracks/real-asr/lyrics")
    assert response.status_code == 200
    texts = [line["text"] for line in response.json()["lines"]]
    assert "Thank you." not in texts
    assert texts[0] == "Walking down the river where the lanterns used to glow"
    assert len(texts) == 5


class _NoLrclib:
    def fetch_synced(self, track: Track) -> str | None:
        return None


class _PresignTransport:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def post(self, path: str, payload: object) -> dict[str, object]:
        raise AssertionError("unexpected POST")

    def get(self, path: str, params: object) -> dict[str, object]:
        return {
            "stable_id": path.rsplit("/", 1)[-1],
            "expires_in_seconds": 900,
            "url": "http://127.0.0.1/asr",
            "content_hash": hashlib.sha256(self.body).hexdigest(),
            "size_bytes": len(self.body),
        }


def test_fetch_records_instrumental_for_hallucinated_transcript(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the hub transcript is only "Thank you." [then] instrumental, no cache, [else stop]."""
    stable_id = "halluc-track"
    (tmp_path / "state").mkdir()
    conn = sqlite3.connect(tmp_path / "state" / "state.db")
    conn.execute(
        "CREATE TABLE tracks (stable_id TEXT PRIMARY KEY, title TEXT, artists_json TEXT,"
        " duration_ms INTEGER, deleted_at TEXT)"
    )
    conn.execute("INSERT INTO tracks VALUES (?, 'T', '[\"A\"]', 180000, NULL)", (stable_id,))
    conn.commit()
    conn.close()
    stem_index.save_cached_index(tmp_path, {stable_id: {"vocals.wav": "a" * 64}})
    words = [
        {"word": word, "start_s": start, "end_s": start + 0.4}
        for start in (20.0, 50.0, 80.0)
        for word in ("Thank", "you.")
    ]
    body = json.dumps(
        {"schema_version": 1, "stable_id": stable_id, "vocals_sha256": "a" * 64,
         "language": "en", "words": words}
    ).encode("utf-8")
    monkeypatch.setattr("apps.cloud.asset_store.fetch_presigned_bytes", lambda url, h: body)
    service = LyricsFetchService(
        tmp_path,
        provider=_NoLrclib(),
        asr_provider=AsrLyricsProvider(
            tmp_path, transport=_PresignTransport(body), machine_id="m"
        ),
    )
    result = service.fetch_or_resolve(Track(stable_id, "A", "T", 180))
    assert result.outcome == "instrumental"
    assert load(cache_path(tmp_path, stable_id)) is None
    verdict = load_verdict(tmp_path, stable_id)
    assert verdict is not None and verdict.outcome == "instrumental"


# ----- every reader agrees with GET /lyrics -----------------------------------


def _seed_thanks_only_and_real(data_dir: Path) -> None:
    target = cache_path(data_dir, THANKS_ONLY_ID)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(THANKS_ONLY, target)
    write(cache_path(data_dir, "real-asr"), Lyrics("real-asr", "asr", REAL_WITH_FILL))


def test_cached_ids_agree_with_the_lyrics_route(
    lyrics_client: TestClient, tmp_path: Path
) -> None:
    """[if] cached-ids is listed [then] it holds exactly the ids /lyrics serves, [else stop]."""
    _seed_thanks_only_and_real(tmp_path)
    listed = set(lyrics_client.get("/api/v1/tracks/lyrics-cached-ids").json()["stable_ids"])
    served = {
        sid
        for sid in (THANKS_ONLY_ID, "real-asr")
        if lyrics_client.get(f"/api/v1/tracks/{sid}/lyrics").status_code == 200
    }
    assert listed == served == {"real-asr"}


def test_cached_ids_mutation_control_unfiltered_reader_disagrees(
    lyrics_client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] valid_lyrics_ids skips the filter [then] thanks-only is listed, [else stop]."""
    _seed_thanks_only_and_real(tmp_path)
    monkeypatch.setattr(
        "apps.webui.server.routes.ingest_job.servable_lyrics", lambda lyrics: lyrics
    )
    listed = set(lyrics_client.get("/api/v1/tracks/lyrics-cached-ids").json()["stable_ids"])
    assert THANKS_ONLY_ID in listed
    assert lyrics_client.get(f"/api/v1/tracks/{THANKS_ONLY_ID}/lyrics").status_code == 404


def test_lyrics_available_flag_agrees_with_the_route(tmp_path: Path) -> None:
    """[if] lyrics_available is computed [then] thanks-only False, real True, [else stop]."""

    _seed_thanks_only_and_real(tmp_path)
    flags = _lyrics_available_bulk(tmp_path, [THANKS_ONLY_ID, "real-asr"])
    assert flags == {THANKS_ONLY_ID: False, "real-asr": True}


def test_coverage_counts_hallucination_cache_as_terminal(tmp_path: Path) -> None:
    """[if] coverage asks about the thanks-only cache [then] terminal, not done, [else stop]."""

    _seed_thanks_only_and_real(tmp_path)
    done, corrupt = valid_lyrics_ids(cache_path(tmp_path, "x").parent)
    assert done == {"real-asr"} and corrupt == set()
    assert lyrics_terminal_ids(tmp_path, [THANKS_ONLY_ID], {}) == {THANKS_ONLY_ID}


def test_fetch_of_cached_hallucination_resolves_instrumental(tmp_path: Path) -> None:
    """[if] a job fetches the thanks-only entry [then] it resolves instrumental, [else stop]."""
    _seed_thanks_only_and_real(tmp_path)
    service = LyricsFetchService(tmp_path, provider=_NoLrclib())
    result = service.fetch_or_resolve(Track(THANKS_ONLY_ID, "Invented Artist", "Invented Instrumental", 437))
    assert result.outcome == "instrumental"


def test_search_index_never_holds_hallucination_lines(tmp_path: Path) -> None:
    """[if] the index is built [then] "transcript emily beynon" finds nothing, [else stop]."""

    _seed_thanks_only_and_real(tmp_path)
    batch = index_batch(tmp_path)
    assert (batch.docs_indexed, batch.corrupt, batch.pending, batch.done) == (1, 1, 0, True)
    assert search_documents(tmp_path, "transcript Orla Venkettle") == ([], 0)
    assert search_documents(tmp_path, "thank you") == ([], 0)
    assert search_documents(tmp_path, "lanterns") == (["real-asr"], 1)


# ----- lyrics_asr publication hygiene (#11394) --------------------------------


def test_lyrics_asr_fixtures_use_non_library_stable_ids() -> None:
    """[if] a lyrics_asr cache is read [then] its stable_id is synthetic, [else stop]."""
    for name in CACHE_FIXTURE_NAMES:
        payload = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
        stable_id = payload["stable_id"]
        assert stable_id == synthetic_stable_id(name)
        assert stable_id not in REAL_LIBRARY_STABLE_IDS


def test_lyrics_asr_fixtures_carry_no_captured_song_lyrics() -> None:
    """[if] lyrics_asr lines are scanned [then] no captured song fragment remains, [else stop]."""
    for name in CACHE_FIXTURE_NAMES:
        payload = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
        joined = "\n".join(line["text"] for line in payload["lines"])
        for fragment in BANNED_CAPTURED_LYRIC_FRAGMENTS:
            assert fragment not in joined


def test_lyrics_asr_directory_has_no_real_named_caches() -> None:
    """[if] lyrics_asr is listed [then] no real_* cache json is present, [else stop]."""
    assert not any(path.name.startswith("real_") for path in FIXTURES.glob("*.json"))


@pytest.mark.parametrize("name", CACHE_FIXTURE_NAMES)
def test_lyrics_asr_reader_fixture_paths_exist(name: str) -> None:
    """[if] the two reader tests name a fixture [then] that path exists, [else stop]."""
    assert (FIXTURES / name).is_file()


@pytest.mark.requirement("SEARCH-NAV-11966")
def test_fuzzy_also_search_does_not_resurrect_hallucination_lines(tmp_path: Path) -> None:
    """[if] fuzzy search runs on a hallucination-only cache [then] no hit, [else stop]."""

    _seed_thanks_only_and_real(tmp_path)
    index_batch(tmp_path)
    assert search_documents(tmp_path, "thank you") == ([], 0)
    assert search_documents(tmp_path, "thnak you") == ([], 0)
