"""CAT-16794: the track_sources store, the importer's writes and the backfill.

- [if] an import or backfill leaves a matched track without a source row [then] the Source column is blank, [else stop].
- [if] a dry run or the backfill writes anything beyond source rows [then] it changes the library, [else stop].
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from apps.shared.state import schema as state_schema
from apps.spotify.client import SpotifyClient, SpotifyPlaylist, SpotifyTrack
from apps.spotify.matcher_adapter import MatchedPair, MatchResult
from apps.spotify.source_backfill import backfill_spotify_sources
from apps.spotify.state_writer import ensure_aux_tables, synthetic_stable_id, write_playlist_and_pending
from apps.spotify.track_sources import (
    TrackSource,
    derived_source,
    record_sources,
    sources_for_tracks,
    spotify_playlist_source,
)

pytestmark = pytest.mark.requirement("CAT-16794")


def _insert_track(conn: sqlite3.Connection, sid: str, *, title: str, artist: str, isrc: str | None, ms: int) -> None:
    conn.execute(
        """INSERT INTO tracks
           (stable_id, stable_id_tier, title, artists_json, album, isrc,
            duration_ms, file_path, content_hash, created_at, updated_at)
           VALUES (?, 'isrc', ?, ?, 'A', ?, ?, ?, NULL, '2026-01-01', '2026-01-01')""",
        (sid, title, json.dumps([artist]), isrc, ms, f"/music/{sid}.mp3"),
    )


@pytest.fixture
def state_conn(tmp_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(tmp_path / "state.db", isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    state_schema.apply_migrations(conn)
    ensure_aux_tables(conn)
    _insert_track(conn, "s1", title="Outrage", artist="Inner Sense", isrc="GBABC2600001", ms=266000)
    _insert_track(conn, "s2", title="Serenade", artist="Levi Sct", isrc=None, ms=180000)
    return conn


def _src(sid: str, *, title: str, artist: str, isrc: str | None, ms: int) -> SpotifyTrack:
    return SpotifyTrack(
        spotify_id=sid,
        spotify_uri=f"spotify:track:{sid}",
        isrc=isrc,
        title=title,
        artists=(artist,),
        album="Alb",
        duration_ms=ms,
        is_local=False,
    )


# ----- store ----------------------------------------------------------------------


def test_sources_read_first_found_first_and_isrc_is_never_downgraded(state_conn: sqlite3.Connection) -> None:
    """[if] a later write reorders sources or downgrades an isrc match [then] the cell shows the wrong first source, [else stop]."""
    oltf = spotify_playlist_source("p1", "OLTF", "artist_title")
    viva = spotify_playlist_source("p2", "Viva 26", "isrc")
    record_sources(state_conn, [("s1", oltf)], now="2026-11-01T00:00:00+00:00")
    record_sources(state_conn, [("s1", viva)], now="2026-11-02T00:00:00+00:00")
    record_sources(
        state_conn, [("s1", spotify_playlist_source("p2", "Viva 27", "artist_title"))], now="2026-11-03T00:00:00+00:00"
    )

    got = sources_for_tracks(state_conn, ["s1", "s2"])

    assert [s.name for s in got["s1"]] == ["OLTF", "Viva 27"], "first-found first; a rename follows the playlist"
    assert got["s1"][1].matched_by == "isrc", "an isrc row is never downgraded to artist_title"
    assert got["s1"][0].url == "https://open.spotify.com/playlist/p1"
    assert "s2" not in got


def test_sources_read_is_empty_without_the_table(tmp_path: Path) -> None:
    """[if] a database without track_sources raises on read [then] every listing fails before the first import, [else stop]."""
    conn = sqlite3.connect(tmp_path / "bare.db")
    assert sources_for_tracks(conn, ["s1"]) == {}


def test_derived_source_rekordbox_then_folder_then_none() -> None:
    """[if] an unsourced track derives no rekordbox or folder source [then] local tracks look unsourced, [else stop]."""
    assert derived_source(has_rb_mapping=True, file_path="/m/a.mp3") == TrackSource(
        "rekordbox", "rekordbox", "rekordbox", None, "library"
    )
    folder = derived_source(has_rb_mapping=False, file_path="/Users/USER/Music/Bought/a.mp3")
    assert folder is not None and (folder.service, folder.name, folder.url) == ("local", "Bought", None)
    assert derived_source(has_rb_mapping=False, file_path="C:\\Music\\Bought\\a.mp3") is not None
    assert derived_source(has_rb_mapping=False, file_path="spotify:track:abc") is None
    assert derived_source(has_rb_mapping=False, file_path=None) is None


def test_record_refuses_a_derived_matched_by(state_conn: sqlite3.Connection) -> None:
    """[if] a derived source is stored [then] the fallback hides a real source later, [else stop]."""
    with pytest.raises(ValueError, match="folder"):
        record_sources(state_conn, [("s1", TrackSource("local", "/m", "m", None, "folder"))], now="x")


# ----- importer ---------------------------------------------------------------------


def test_import_records_matched_and_placeholder_tracks_as_sourced(state_conn: sqlite3.Connection) -> None:
    """[if] an import leaves its tracks without a source row [then] new purchases show no Source, [else stop]."""
    matched = _src("t1", title="Outrage", artist="Inner Sense", isrc="GBABC2600001", ms=266000)
    missing = _src("t9", title="Not Owned", artist="Nobody", isrc=None, ms=1000)
    from apps.spotify.matcher_adapter import LocalTrack

    target = LocalTrack(
        stable_id="s1", isrc="GBABC2600001", title="Outrage", artists=("Inner Sense",), duration_ms=266000
    )
    result = MatchResult(
        pairs=[
            MatchedPair(matched, target, 1.0, ("isrc", "title"), "matched"),
            MatchedPair(missing, None, 0.0, (), "unmatched"),
        ]
    )
    playlist = SpotifyPlaylist(
        id="plOLTF", name="OLTF", snapshot_id="s", owner="me", description="", tracks=(matched, missing)
    )

    write_playlist_and_pending(
        state_conn, playlist, result, backup_path=Path("/tmp/b"), reversal_script_path=Path("/tmp/r")
    )

    got = sources_for_tracks(state_conn, ["s1", synthetic_stable_id(missing.spotify_uri)])
    assert [(s.name, s.matched_by) for s in got["s1"]] == [("OLTF", "isrc")]
    assert [s.matched_by for s in got[synthetic_stable_id(missing.spotify_uri)]] == ["placeholder"]


# ----- backfill ---------------------------------------------------------------------


class _FakeSpotipy:
    """The spotipy calls the backfill makes: /me, /me/playlists, a playlist's tracks."""

    def __init__(self, playlists: list[dict[str, Any]], tracks: dict[str, list[SpotifyTrack]]) -> None:
        self._playlists = playlists
        self._tracks = tracks

    def me(self) -> dict[str, Any]:
        return {"id": "me", "display_name": "Me"}

    def current_user_playlists(self, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        page = self._playlists[offset : offset + limit]
        return {"items": page, "next": None, "total": len(self._playlists), "offset": offset, "limit": limit}

    def playlist(self, playlist_id: str, fields: str | None = None) -> dict[str, Any]:
        return {"id": playlist_id, "name": playlist_id, "snapshot_id": "s", "owner": {"id": "me"}, "description": ""}

    def playlist_items(
        self, playlist_id: str, limit: int = 100, offset: int = 0, additional_types: tuple[str, ...] = ("track",)
    ) -> dict[str, Any]:
        items = [
            {
                "track": {
                    "id": t.spotify_id,
                    "uri": t.spotify_uri,
                    "name": t.title,
                    "artists": [{"name": a} for a in t.artists],
                    "album": {"name": t.album},
                    "duration_ms": t.duration_ms,
                    "external_ids": {"isrc": t.isrc} if t.isrc else {},
                    "is_local": False,
                    "type": "track",
                }
            }
            for t in self._tracks[playlist_id]
        ]
        return {"items": items[offset : offset + limit], "next": None, "total": len(items)}


def _playlist_row(pid: str, name: str, owner: str) -> dict[str, Any]:
    return {
        "id": pid,
        "name": name,
        "owner": {"id": owner, "display_name": owner},
        "collaborative": False,
        "public": False,
        "tracks": {"total": 1},
        "images": [],
        "snapshot_id": "s",
    }


@pytest.mark.requirement("CAT-16794")
def test_backfill_matches_by_isrc_then_artist_title_and_reads_owned_playlists_only(
    state_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """[if] the backfill misses ISRC or title-and-artist matches or reads followed playlists [then] sources are wrong, [else stop]."""
    fake = _FakeSpotipy(
        [_playlist_row("pA", "Viva 26", "me"), _playlist_row("pB", "Someone's Mix", "other")],
        {
            "pA": [
                _src("t1", title="Outrage", artist="Inner Sense", isrc="GBABC2600001", ms=1),
                _src("t2", title="Serenade", artist="Levi Sct", isrc=None, ms=180000),
                _src("t3", title="Unknown Song", artist="Stranger", isrc=None, ms=200000),
            ],
            "pB": [_src("t4", title="Serenade", artist="Levi Sct", isrc=None, ms=180000)],
        },
    )
    client = SpotifyClient(fake, cache_dir=tmp_path / "cache")

    summary = backfill_spotify_sources(state_conn, client=client)

    assert (summary.playlists_read, summary.playlists_skipped_followed) == (1, 1)
    assert summary.tracks_sourced == {"s1", "s2"}
    got = sources_for_tracks(state_conn, ["s1", "s2"])
    assert [(s.name, s.matched_by) for s in got["s1"]] == [("Viva 26", "isrc")]
    assert [(s.name, s.matched_by) for s in got["s2"]] == [("Viva 26", "artist_title")]
    memberships = state_conn.execute("SELECT COUNT(*) FROM playlist_memberships").fetchone()[0]
    assert memberships == 0, "the backfill writes sources only, never playlists"


@pytest.mark.requirement("CAT-16794")
def test_backfill_dry_run_writes_nothing(state_conn: sqlite3.Connection, tmp_path: Path) -> None:
    """[if] a dry run writes a source row [then] it is not a dry run, [else stop]."""
    fake = _FakeSpotipy(
        [_playlist_row("pA", "Viva 26", "me")],
        {"pA": [_src("t1", title="Outrage", artist="Inner Sense", isrc="GBABC2600001", ms=1)]},
    )
    summary = backfill_spotify_sources(state_conn, client=SpotifyClient(fake, cache_dir=tmp_path / "c"), dry_run=True)
    assert summary.tracks_sourced == {"s1"}
    assert sources_for_tracks(state_conn, ["s1"]) == {}


def test_the_first_source_is_the_playlist_the_track_was_added_to_first(state_conn: sqlite3.Connection) -> None:
    """[if] the first source is the last playlist written instead of the earliest Spotify add [then] the cell names the wrong playlist, [else stop]."""
    later = spotify_playlist_source("pL", "Recent Mix", "isrc", added_at="2026-10-01T10:00:00Z")
    earlier = spotify_playlist_source("pE", "Where I Found It", "artist_title", added_at="2024-03-05T09:00:00Z")
    record_sources(state_conn, [("s1", later)], now="2026-11-23T00:00:00+00:00")
    record_sources(state_conn, [("s1", earlier)], now="2026-11-23T00:00:01+00:00")
    assert [s.name for s in sources_for_tracks(state_conn, ["s1"])["s1"]] == ["Where I Found It", "Recent Mix"]
    # A rerun without Spotify's add time keeps the earlier stored one.
    record_sources(
        state_conn, [("s1", spotify_playlist_source("pE", "Where I Found It", "isrc"))], now="2026-11-24T00:00:00+00:00"
    )
    stored = state_conn.execute("SELECT added_at FROM track_sources WHERE source_id = 'pE'").fetchone()[0]
    assert stored == "2024-03-05T09:00:00+00:00"
