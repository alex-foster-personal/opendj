"""LIBUX-16794: the library Source column's wire data and its agent route.

- [if] a listing page reads track_sources once per row [then] large crates stall, [else stop].
- [if] a track found in a Spotify playlist lacks that playlist's name and URL [then] the cell is blank, [else stop].
- [if] a track with no stored source shows nothing [then] local tracks look unsourced, [else stop].
- [if] GET /tracks/{sid}/sources disagrees with the listing row [then] agents and the UI disagree, [else stop].
- [if] the index omits sources [then] the All Tracks view shows an empty column, [else stop].

The cell (icon, linked name, "+N" with the rest on hover) is proven in
apps/webui/frontend/tests/unit/library-source-column.test.mjs.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.shared.state import db as state_db
from apps.spotify import track_sources
from apps.spotify.state_aux import ensure_aux_tables
from apps.webui.server.app import create_app
from apps.webui.server.rb_vendor_pkg import track_rows
from apps.webui.server.sqlite_backend import SqliteBackend

pytestmark = pytest.mark.requirement("LIBUX-16794")

TWO = "a" * 40  # in two Spotify playlists
LOCAL = "b" * 40  # no stored source: derives its folder
VIVA = "1If7vz2xxjrDVrWg9igq0H"
OLTF = "1GxhwEBSNpxMLoik4WsRuz"


def _make_state_db(path: Path) -> None:
    conn = state_db.open_rw(path)
    try:
        ensure_aux_tables(conn)
        for sid, title, file_path in ((TWO, "Harbor", "/music/Bought/h.mp3"), (LOCAL, "Lumen", "/music/Promos/l.mp3")):
            conn.execute(
                "INSERT INTO tracks (stable_id, stable_id_tier, title, file_path, created_at, updated_at) "
                "VALUES (?, 'inferred', ?, ?, '2026-11-01', '2026-11-01')",
                (sid, title, file_path),
            )
        track_sources.record_sources(
            conn,
            [(TWO, track_sources.spotify_playlist_source(OLTF, "OLTF", "isrc"))],
            now="2026-11-01T00:00:00+00:00",
        )
        track_sources.record_sources(
            conn,
            [(TWO, track_sources.spotify_playlist_source(VIVA, "Viva 26", "artist_title"))],
            now="2026-11-02T00:00:00+00:00",
        )
        conn.execute(
            "INSERT INTO playlists (playlist_id, name, vendor, vendor_pl_id, created_at, updated_at) "
            "VALUES ('pl-src', 'Src', 'webui', 'w-1', '2026-11-01', '2026-11-01')"
        )
        for position, sid in enumerate((TWO, LOCAL)):
            conn.execute(
                "INSERT INTO playlist_memberships (playlist_id, stable_id, position) VALUES ('pl-src', ?, ?)",
                (sid, position),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    state_path = tmp_path / "state.db"
    _make_state_db(state_path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent.master.plain.db")
    monkeypatch.setattr(rb_config, "STATE_DB", state_path)
    app = create_app(
        backend=SqliteBackend(state_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        state_db_path=str(state_path),
        mount_frontend=False,
    )
    with TestClient(app) as test_client:
        yield test_client


EXPECTED = {
    TWO: [
        {
            "service": "spotify",
            "source_id": OLTF,
            "name": "OLTF",
            "url": f"https://open.spotify.com/playlist/{OLTF}",
            "matched_by": "isrc",
        },
        {
            "service": "spotify",
            "source_id": VIVA,
            "name": "Viva 26",
            "url": f"https://open.spotify.com/playlist/{VIVA}",
            "matched_by": "artist_title",
        },
    ],
    LOCAL: [{"service": "local", "source_id": "/music/Promos", "name": "Promos", "url": None, "matched_by": "folder"}],
}


def _sources(rows: list[dict]) -> dict[str, list[dict]]:
    return {row["stable_id"]: row["sources"] for row in rows}


def test_playlist_listing_and_index_rows_carry_sources(client: TestClient) -> None:
    """[if] playlist detail, /tracks or /tracks/index is read [then] each row carries its sources, [else stop]."""
    assert _sources(client.get("/api/v1/playlists/pl-src").json()["tracks"]) == EXPECTED
    listing = client.get("/api/v1/tracks", params={"limit": 50, "include_non_music": "true"})
    assert listing.status_code == 200, listing.text
    assert _sources(listing.json()["items"]) == EXPECTED
    index = client.get("/api/v1/tracks/index", params={"include_non_music": "true"})
    assert index.status_code == 200, index.text
    assert _sources(index.json()["items"]) == EXPECTED


def test_a_page_reads_track_sources_once(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a two-row playlist page is read [then] track_sources is queried once, not once per row, [else stop]."""
    statements: list[str] = []
    real = track_sources.sources_for_tracks

    def counting(conn: sqlite3.Connection, stable_ids: Sequence[str]) -> dict:
        conn.set_trace_callback(statements.append)
        try:
            return real(conn, stable_ids)
        finally:
            conn.set_trace_callback(None)

    monkeypatch.setattr(track_rows, "sources_for_tracks", counting)
    assert len(client.get("/api/v1/playlists/pl-src").json()["tracks"]) == 2
    assert len([sql for sql in statements if "FROM track_sources" in sql]) == 1, statements


def test_agent_route_matches_the_listing_and_404s_an_unknown_track(client: TestClient) -> None:
    """[if] GET /tracks/{sid}/sources is read [then] it equals the row's sources; unknown ids 404, [else stop]."""
    for sid, sources in EXPECTED.items():
        response = client.get(f"/api/v1/tracks/{sid}/sources")
        assert response.status_code == 200, response.text
        assert response.json() == {"stable_id": sid, "sources": sources}
    missing = client.get(f"/api/v1/tracks/{'f' * 40}/sources")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "TRACK_NOT_FOUND"
