"""HTTP contract for linking an ODJ playlist to an imported Spotify playlist (#15214)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.shared.state import schema as state_schema
from apps.spotify.state_aux import ensure_aux_tables, fetch_playlist_link
from apps.webui.server.app import create_app
from apps.webui.server.routes.spotify_playlist_links import router

REQ = "SPOT-16128"
VENDOR_PL_ID = "37i9dQZF1DXcBWIGoYBM5M"
SPOTIFY_PL = f"spotify:{VENDOR_PL_ID}"
ODJ_PL = "webui:odj1"
TS = "2026-11-18T00:00:00Z"


# ----- fixtures -------------------------------------------------------------


def _make_client(tmp_path: Path, *, with_aux: bool = True) -> tuple[TestClient, sqlite3.Connection, Path]:
    """Mount only this router around a real, test-local state DB."""
    db_path = tmp_path / "state.db"
    conn = sqlite3.connect(db_path, isolation_level=None)
    state_schema.apply_migrations(conn)
    if with_aux:
        ensure_aux_tables(conn)
    app = FastAPI()
    app.state.state_db_path = db_path
    app.include_router(router, prefix="/api/v1")
    return TestClient(app), conn, db_path


def _playlist(conn: sqlite3.Connection, playlist_id: str, vendor: str, vendor_pl_id: str) -> None:
    conn.execute(
        "INSERT INTO playlists (playlist_id, name, vendor, vendor_pl_id, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (playlist_id, playlist_id, vendor, vendor_pl_id, TS, TS),
    )


def _track(
    conn: sqlite3.Connection,
    stable_id: str,
    *,
    title: str,
    artists: list[str],
    duration_ms: int | None,
    isrc: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO tracks (stable_id, stable_id_tier, title, artists_json, isrc, duration_ms, "
        "created_at, updated_at) VALUES (?, 'inferred', ?, ?, ?, ?, ?, ?)",
        (stable_id, title, json.dumps(artists), isrc, duration_ms, TS, TS),
    )


def _member(conn: sqlite3.Connection, playlist_id: str, stable_id: str, position: int) -> None:
    conn.execute(
        "INSERT INTO playlist_memberships (playlist_id, stable_id, position) VALUES (?, ?, ?)",
        (playlist_id, stable_id, position),
    )


def _pending(
    conn: sqlite3.Connection,
    *,
    position: int,
    title: str,
    artist: str,
    duration_ms: int,
    isrc: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO pending_tracks (playlist_id, position, spotify_uri, isrc, title, artist, album, "
        "duration_ms, suggested_sources_json, status, added_at) "
        "VALUES (?, ?, ?, ?, ?, ?, '', ?, '{}', 'pending', ?)",
        (SPOTIFY_PL, position, f"spotify:track:t{position}", isrc, title, artist, duration_ms, TS),
    )


def _seed(conn: sqlite3.Connection) -> None:
    """ODJ playlist with four tracks; Spotify playlist with five, overlapping by rule.

    Spotify side:
      pos 0 member ``same`` (also in the ODJ playlist)          -> matched, isrc
      pos 1 pending, ISRC equal to ODJ ``isrc_hit``             -> matched, isrc
      pos 2 pending, title + artist + duration of ``fuzzy``     -> review, not linked
      pos 3 pending, title only of ``title_only``               -> unmatched, not linked

    Without ISRC the matcher's weights sum to 0.55 (title 0.20, artist 0.15,
    duration 0.20), below the 0.70 accept floor, so a 3-signal fuzzy hit is
    ``review``: only an ISRC hit is linked under the current matcher.
      pos 4 pending, nothing like any ODJ track                 -> unmatched, no target
    """
    _playlist(conn, ODJ_PL, "webui", "odj1")
    _playlist(conn, SPOTIFY_PL, "spotify", VENDOR_PL_ID)
    _track(conn, "same", title="Shared", artists=["A"], duration_ms=200_000, isrc="GBAAA0000001")
    _track(conn, "isrc_hit", title="Other Title", artists=["Z"], duration_ms=100_000, isrc="GBAAA0000002")
    _track(conn, "fuzzy", title="Fuzzy Song", artists=["Band"], duration_ms=300_000)
    _track(conn, "title_only", title="Lonely Title", artists=["Someone"], duration_ms=180_000)
    for position, stable_id in enumerate(["same", "isrc_hit", "fuzzy", "title_only"]):
        _member(conn, ODJ_PL, stable_id, position)
    _member(conn, SPOTIFY_PL, "same", 0)
    _pending(conn, position=1, title="Spotify Name", artist="Q", duration_ms=50_000, isrc="gbaaa0000002")
    _pending(conn, position=2, title="Fuzzy Song (Radio Edit)", artist="Band, Guest", duration_ms=300_900)
    _pending(conn, position=3, title="Lonely Title", artist="Nobody", duration_ms=400_000)
    _pending(conn, position=4, title="Absent", artist="Stranger", duration_ms=10_000)


def _post(client: TestClient, spotify_playlist: str = VENDOR_PL_ID, odj: str = ODJ_PL):
    return client.post(
        "/api/v1/spotify/playlist-links",
        json={"odj_playlist_id": odj, "spotify_playlist": spotify_playlist},
    )


# ----- tests ----------------------------------------------------------------


@pytest.mark.requirement(REQ)
def test_production_app_registers_playlist_link_routes() -> None:
    """[if] the production app boots [then] both link paths mount, [else stop]."""
    paths = create_app(mount_frontend=False).openapi()["paths"]

    assert "/api/v1/spotify/playlist-links" in paths
    assert "/api/v1/spotify/playlist-links/{odj_playlist_id}" in paths


@pytest.mark.requirement(REQ)
def test_post_stores_the_pair_readable_by_fetch_playlist_link(tmp_path: Path) -> None:
    """[if] a link is posted [then] a fresh connection reads its pair, [else stop]."""
    client, conn, db_path = _make_client(tmp_path)
    _seed(conn)

    response = _post(client, f"https://open.spotify.com/playlist/{VENDOR_PL_ID}?si=x")

    assert response.status_code == 200, response.text
    fresh = sqlite3.connect(db_path)
    link = fetch_playlist_link(fresh, VENDOR_PL_ID)
    assert link is not None
    assert (link.spotify_playlist_id, link.odj_playlist_id) == (SPOTIFY_PL, ODJ_PL)
    assert response.json()["created_at"] == link.created_at


@pytest.mark.requirement(REQ)
def test_post_links_only_tracks_the_matcher_accepts(tmp_path: Path) -> None:
    """[if] a matcher rejects a track [then] the route leaves it unlinked, [else stop]."""
    client, conn, _ = _make_client(tmp_path)
    _seed(conn)

    body = _post(client).json()

    linked = {t["spotify_position"]: t for t in body["linked_tracks"]}
    unlinked = {t["spotify_position"]: t for t in body["unlinked_tracks"]}
    assert sorted(linked) == [0, 1]
    assert sorted(unlinked) == [2, 3, 4]
    assert linked[0]["odj_stable_id"] == "same"
    assert linked[1]["odj_stable_id"] == "isrc_hit"
    assert "isrc" in linked[1]["signals"]
    assert all(t["status"] == "matched" for t in linked.values())
    assert unlinked[2]["status"] == "review"
    assert unlinked[2]["odj_stable_id"] == "fuzzy"
    assert sorted(unlinked[2]["signals"]) == ["artist", "duration", "title"]
    assert unlinked[2]["confidence"] < 0.70
    assert unlinked[3]["status"] == "unmatched"
    assert unlinked[4]["status"] == "unmatched"
    assert unlinked[4]["odj_stable_id"] is None


@pytest.mark.requirement(REQ)
def test_post_is_idempotent_and_keeps_created_at(tmp_path: Path) -> None:
    """[if] a link is posted twice [then] it keeps one original row, [else stop]."""
    client, conn, _ = _make_client(tmp_path)
    _seed(conn)

    first = _post(client).json()
    second = _post(client, f"spotify:playlist:{VENDOR_PL_ID}").json()

    assert conn.execute("SELECT COUNT(*) FROM spotify_playlist_links").fetchone()[0] == 1
    assert second["created_at"] == first["created_at"]
    assert second["updated_at"] >= first["updated_at"]


@pytest.mark.requirement(REQ)
@pytest.mark.parametrize(
    ("spotify_playlist", "odj", "status", "code"),
    [
        (VENDOR_PL_ID, "webui:missing", 404, "ODJ_PLAYLIST_NOT_FOUND"),
        ("1234567890123456789012", ODJ_PL, 404, "SPOTIFY_PLAYLIST_NOT_IMPORTED"),
        ("not a playlist", ODJ_PL, 422, "SPOTIFY_PLAYLIST_ID_INVALID"),
        (VENDOR_PL_ID, SPOTIFY_PL, 422, "ODJ_PLAYLIST_NOT_WEBUI"),
    ],
)
def test_post_rejects_bad_input_without_writing(
    tmp_path: Path, spotify_playlist: str, odj: str, status: int, code: str
) -> None:
    """[if] a POST input is invalid [then] it fails without writing, [else stop]."""
    client, conn, _ = _make_client(tmp_path)
    _seed(conn)

    response = _post(client, spotify_playlist, odj)

    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code
    assert conn.execute("SELECT COUNT(*) FROM spotify_playlist_links").fetchone()[0] == 0


@pytest.mark.requirement(REQ)
def test_get_returns_the_stored_link_with_the_same_overlap(tmp_path: Path) -> None:
    """[if] GET follows POST [then] it returns the same link overlap, [else stop]."""
    client, conn, _ = _make_client(tmp_path)
    _seed(conn)
    posted = _post(client).json()

    response = client.get(f"/api/v1/spotify/playlist-links/{ODJ_PL}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["odj_playlist_id"] == ODJ_PL
    assert body["links"] == [posted]


@pytest.mark.requirement(REQ)
@pytest.mark.parametrize("with_aux", [True, False])
def test_get_unlinked_playlist_returns_no_links(tmp_path: Path, with_aux: bool) -> None:
    """[if] an ODJ playlist has no links [then] GET returns an empty list, [else stop]."""
    client, conn, _ = _make_client(tmp_path, with_aux=with_aux)
    _playlist(conn, ODJ_PL, "webui", "odj1")

    response = client.get(f"/api/v1/spotify/playlist-links/{ODJ_PL}")

    assert response.status_code == 200, response.text
    assert response.json() == {"odj_playlist_id": ODJ_PL, "links": []}


@pytest.mark.requirement(REQ)
def test_get_unknown_playlist_is_404(tmp_path: Path) -> None:
    """[if] an ODJ playlist is unknown [then] GET returns 404, [else stop]."""
    client, _, _ = _make_client(tmp_path)

    response = client.get("/api/v1/spotify/playlist-links/webui:missing")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "ODJ_PLAYLIST_NOT_FOUND"


@pytest.mark.requirement(REQ)
@pytest.mark.parametrize(
    ("playlist_id", "code"),
    [
        (ODJ_PL, "ODJ_PLAYLIST_NOT_FOUND"),
        (SPOTIFY_PL, "SPOTIFY_PLAYLIST_NOT_IMPORTED"),
    ],
)
def test_post_rejects_deleted_playlist_without_writing(tmp_path: Path, playlist_id: str, code: str) -> None:
    """[if] a required playlist is deleted [then] POST treats it as missing, [else stop]."""
    client, conn, _ = _make_client(tmp_path)
    _seed(conn)
    conn.execute("UPDATE playlists SET deleted_at = ? WHERE playlist_id = ?", (TS, playlist_id))

    response = _post(client)

    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == code
    assert conn.execute("SELECT COUNT(*) FROM spotify_playlist_links").fetchone()[0] == 0


@pytest.mark.requirement(REQ)
def test_get_rejects_deleted_odj_playlist(tmp_path: Path) -> None:
    """[if] a linked ODJ playlist is deleted [then] GET treats it as missing, [else stop]."""
    client, conn, _ = _make_client(tmp_path)
    _seed(conn)
    posted = _post(client)
    assert posted.status_code == 200, posted.text
    conn.execute("UPDATE playlists SET deleted_at = ? WHERE playlist_id = ?", (TS, ODJ_PL))

    response = client.get(f"/api/v1/spotify/playlist-links/{ODJ_PL}")

    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "ODJ_PLAYLIST_NOT_FOUND"


@pytest.mark.requirement(REQ)
@pytest.mark.parametrize("playlist_id", [SPOTIFY_PL, ODJ_PL])
def test_deleted_membership_is_excluded_from_overlap(tmp_path: Path, playlist_id: str) -> None:
    """[if] a membership is deleted [then] overlap excludes it without restoring it, [else stop]."""
    client, conn, _ = _make_client(tmp_path)
    _seed(conn)
    posted = _post(client)
    assert posted.status_code == 200, posted.text
    conn.execute(
        "UPDATE playlist_memberships SET deleted_at = ? WHERE playlist_id = ? AND stable_id = ?",
        (TS, playlist_id, "same"),
    )

    get_response = client.get(f"/api/v1/spotify/playlist-links/{ODJ_PL}")
    assert get_response.status_code == 200, get_response.text
    get_link = get_response.json()["links"][0]
    reposted = _post(client)
    assert reposted.status_code == 200, reposted.text

    assert get_link["linked_tracks"] == reposted.json()["linked_tracks"]
    assert get_link["unlinked_tracks"] == reposted.json()["unlinked_tracks"]
    assert [track["spotify_position"] for track in get_link["linked_tracks"]] == [1]
    assert conn.execute(
        "SELECT deleted_at FROM playlist_memberships WHERE playlist_id = ? AND stable_id = ?",
        (playlist_id, "same"),
    ).fetchone() == (TS,)
    if playlist_id == SPOTIFY_PL:
        positions = [
            track["spotify_position"] for key in ("linked_tracks", "unlinked_tracks") for track in get_link[key]
        ]
        assert 0 not in positions
    else:
        unlinked = {track["spotify_position"]: track for track in get_link["unlinked_tracks"]}
        assert unlinked[0]["odj_stable_id"] is None
