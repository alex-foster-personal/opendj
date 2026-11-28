"""SPOT-16794: additive sync of a linked Spotify playlist into its Open DJ playlist.

- [if] a track added on Spotify that the library owns is not appended to the linked playlist [then] the link never syncs, [else stop].
- [if] the sync replaces or reorders the Open DJ playlist [then] hand-made edits are lost, [else stop].
- [if] a track removed on the Open DJ side comes back on the next sync [then] removals cannot stick, [else stop].
- [if] an unowned Spotify track is appended or silently dropped [then] the playlist lies or the gap is hidden, [else stop].
- [if] a dry run appends or marks anything [then] it is not a dry run, [else stop].
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.shared.state import schema as state_schema
from apps.spotify.client import SpotifyClient, SpotifyTrack
from apps.spotify.state_aux import ensure_aux_tables
from apps.spotify.track_sources import sources_for_tracks
from apps.webui.server.routes import spotify_playlist_links
from apps.webui.server.routes.spotify_playlist_links import router

pytestmark = pytest.mark.requirement("SPOT-16794")

VENDOR = "1GxhwEBSNpxMLoik4WsRuz"
ODJ = "48ba83e449f69c1cfc696f2b024c375e3316c6c7"
TS = "2026-11-18T00:00:00+00:00"


class _FakeSpotipy:
    """One Spotify playlist whose track list the test edits between syncs."""

    def __init__(self, tracks: list[SpotifyTrack]) -> None:
        self.tracks = tracks

    def playlist(self, playlist_id: str, fields: str | None = None) -> dict[str, Any]:
        return {"id": playlist_id, "name": "OLTF", "snapshot_id": "s", "owner": {"id": "me"}, "description": ""}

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
            for t in self.tracks
        ]
        return {"items": items[offset : offset + limit], "next": None, "total": len(items)}


def _sp(sid: str, title: str, artist: str, isrc: str | None = None) -> SpotifyTrack:
    return SpotifyTrack(
        spotify_id=sid,
        spotify_uri=f"spotify:track:{sid}",
        isrc=isrc,
        title=title,
        artists=(artist,),
        album="Alb",
        duration_ms=200_000,
        is_local=False,
    )


def _track(conn: sqlite3.Connection, sid: str, title: str, artist: str, isrc: str | None = None) -> None:
    conn.execute(
        "INSERT INTO tracks (stable_id, stable_id_tier, title, artists_json, isrc, duration_ms, file_path, "
        "created_at, updated_at) VALUES (?, 'inferred', ?, ?, ?, 200000, ?, ?, ?)",
        (sid, title, json.dumps([artist]), isrc, f"/music/{sid}.mp3", TS, TS),
    )


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, sqlite3.Connection, _FakeSpotipy]:
    db_path = tmp_path / "state.db"
    conn = sqlite3.connect(db_path, isolation_level=None)
    state_schema.apply_migrations(conn)
    ensure_aux_tables(conn)
    for playlist_id, name, vendor, vendor_pl_id in (
        (ODJ, "OLTF v1", "webui", "w1"),
        (f"spotify:{VENDOR}", "OLTF", "spotify", VENDOR),
    ):
        conn.execute(
            "INSERT INTO playlists (playlist_id, name, vendor, vendor_pl_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (playlist_id, name, vendor, vendor_pl_id, TS, TS),
        )
    conn.execute(
        "INSERT INTO spotify_playlist_links VALUES (?, ?, ?, ?, ?)", (VENDOR, f"spotify:{VENDOR}", ODJ, TS, TS)
    )
    _track(conn, "hand", "Hand Picked", "Me")  # only on the Open DJ side
    _track(conn, "both", "Outrage", "Inner Sense", isrc="GBABC2600001")
    _track(conn, "owned", "Serenade", "Levi Sct")
    _track(conn, "later", "Bring It Bach", "Levi Sct")
    for position, sid in enumerate(("hand", "both")):
        conn.execute(
            "INSERT INTO playlist_memberships (playlist_id, stable_id, position) VALUES (?, ?, ?)", (ODJ, sid, position)
        )
    fake = _FakeSpotipy(
        [
            _sp("t1", "Outrage", "Inner Sense", isrc="GBABC2600001"),
            _sp("t2", "Serenade", "Levi Sct"),
            _sp("t3", "Not Bought", "Stranger"),
        ]
    )
    monkeypatch.setattr(
        spotify_playlist_links,
        "_spotify_import_client",
        lambda interactive: SpotifyClient(fake, cache_dir=tmp_path / "cache"),
    )
    app = FastAPI()
    app.state.state_db_path = db_path
    app.include_router(router, prefix="/api/v1")
    with TestClient(app) as client:
        yield client, conn, fake


def _members(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT stable_id FROM playlist_memberships WHERE playlist_id = ? AND deleted_at IS NULL "
        "ORDER BY COALESCE(order_key, printf('%08d', position)), position",
        (ODJ,),
    ).fetchall()
    return [r[0] for r in rows]


def test_sync_appends_owned_new_tracks_after_the_hand_made_order(env) -> None:
    client, conn, _ = env
    response = client.post(f"/api/v1/spotify/playlist-links/{ODJ}:sync")
    assert response.status_code == 200, response.text
    (link,) = response.json()["links"]
    assert link["added"] == ["owned"]
    assert link["already_in_playlist"] == 1
    assert link["not_owned"] == ["Stranger - Not Bought"]
    assert link["new_on_spotify"] == 3
    assert _members(conn) == ["hand", "both", "owned"], "appended at the end, nothing replaced or reordered"
    got = sources_for_tracks(conn, ["both", "owned"])
    assert [s.name for s in got["owned"]] == ["OLTF"]
    assert [s.matched_by for s in got["both"]] == ["isrc"]


def test_a_removed_track_stays_removed_and_only_new_spotify_tracks_follow(env) -> None:
    client, conn, fake = env
    assert client.post(f"/api/v1/spotify/playlist-links/{ODJ}:sync").status_code == 200
    conn.execute(
        "UPDATE playlist_memberships SET deleted_at = ? WHERE playlist_id = ? AND stable_id = 'owned'", (TS, ODJ)
    )
    fake.tracks.append(_sp("t4", "Bring It Bach", "Levi Sct"))

    (link,) = client.post("/api/v1/spotify/playlist-links:sync").json()["links"]

    assert link["added"] == ["later"]
    assert link["new_on_spotify"] == 1
    assert _members(conn) == ["hand", "both", "later"]


def test_dry_run_reports_and_writes_nothing(env) -> None:
    client, conn, _ = env
    body = client.post(f"/api/v1/spotify/playlist-links/{ODJ}:sync", params={"dry_run": "true"}).json()
    assert body["dry_run"] is True
    assert body["links"][0]["added"] == ["owned"]
    assert _members(conn) == ["hand", "both"]
    assert conn.execute("SELECT COUNT(*) FROM spotify_link_sync_seen").fetchone()[0] == 0


def test_a_playlist_with_no_live_link_is_404(env) -> None:
    client, _, _ = env
    response = client.post("/api/v1/spotify/playlist-links/webui:nope:sync")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "PLAYLIST_LINK_NOT_FOUND"
