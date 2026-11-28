"""LIBUX-13845: the Last Played column, one bulk play-log read per listing page (issue #9736).

- [if] a page of rows reads the play log once per row [then] large crates stall, [else stop].
- [if] a played track's row lacks its newest play-log time [then] Last Played is blank, [else stop].
- [if] a never-played track carries a value [then] the cell shows a made-up day, [else stop].
- [if] a play POSTed to /tracks/{sid}/plays is missing from the next list read [then] the column is stale, [else stop].

The hidden-columns pref (last_played hidden by default, PUT-able) is proven in
tests/webui/test_ui_prefs_library_hidden_columns.py; the YYYY-MM-DD cell and the
newest-first sort in apps/webui/frontend/tests/unit/library-last-played-column.test.mjs.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.shared.state import db as state_db
from apps.shared.state import play_log
from apps.webui.server.app import create_app
from apps.webui.server.rb_vendor_pkg import track_rows
from apps.webui.server.rb_vendor_pkg.track_rows import latest_played_at
from apps.webui.server.sqlite_backend import SqliteBackend

PLAYED = "a" * 40  # played twice, newest Thu 12 Nov 2026 21:15Z
NEVER = "b" * 40  # never played
LATER = "c" * 40  # played for the first time through the HTTP route in the test
NEWEST = "2026-11-12T21:15:00.000000+00:00"


def _make_state_db(path: Path) -> None:
    conn = state_db.open_rw(path)
    try:
        for sid, title in ((PLAYED, "Harbor"), (NEVER, "Lumen"), (LATER, "Nest")):
            conn.execute(
                "INSERT INTO tracks (stable_id, stable_id_tier, title, file_path, created_at, updated_at) "
                "VALUES (?, 'inferred', ?, ?, '2026-11-01', '2026-11-01')",
                (sid, title, f"/music/{sid[0]}.mp3"),
            )
        for play_id, ts in (("load-0001", "2026-11-10T20:00:00.000000+00:00"), ("load-0002", NEWEST)):
            play_log.record_play(
                conn, PLAYED, play_id=play_id, audible_s=90.0, deck=1, duration_ms=200_000, ts=ts, actor="test"
            )
        conn.execute(
            "INSERT INTO playlists (playlist_id, name, vendor, vendor_pl_id, created_at, updated_at) "
            "VALUES ('pl-lp', 'LP', 'rekordbox', 'rb-pl-1', '2026-11-01', '2026-11-01')"
        )
        for position, sid in enumerate((PLAYED, NEVER, LATER)):
            conn.execute(
                "INSERT INTO playlist_memberships (playlist_id, stable_id, position) VALUES ('pl-lp', ?, ?)",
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


def _last_played(rows: list[dict]) -> dict[str, str | None]:
    return {row["stable_id"]: row["last_played_at"] for row in rows}


@pytest.mark.requirement("LIBUX-13845")
def test_playlist_page_reads_the_play_log_once(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a three-row playlist page is read [then] the play log is queried once, not once per row, [else stop]."""
    statements: list[str] = []
    real = play_log.bulk_own_plays

    def counting(conn: sqlite3.Connection, stable_ids: Sequence[str]) -> dict[str, play_log.OwnPlays]:
        conn.set_trace_callback(statements.append)
        try:
            return real(conn, stable_ids)
        finally:
            conn.set_trace_callback(None)

    monkeypatch.setattr(track_rows.play_log, "bulk_own_plays", counting)
    body = client.get("/api/v1/playlists/pl-lp").json()
    assert len(body["tracks"]) == 3
    assert len([sql for sql in statements if "FROM events" in sql]) == 1, statements


@pytest.mark.requirement("LIBUX-13845")
def test_rows_carry_the_newest_play_and_null_when_never_played(client: TestClient) -> None:
    """[if] GET /playlists/{id} or /tracks is read [then] played rows carry the newest play, unplayed ones null, [else stop]."""
    expected = {PLAYED: NEWEST, NEVER: None, LATER: None}
    assert _last_played(client.get("/api/v1/playlists/pl-lp").json()["tracks"]) == expected
    listing = client.get("/api/v1/tracks", params={"limit": 50, "include_non_music": "true"})
    assert listing.status_code == 200, listing.text
    assert _last_played(listing.json()["items"]) == expected


@pytest.mark.requirement("LIBUX-13845")
def test_a_recorded_play_shows_on_the_next_list_read(client: TestClient) -> None:
    """[if] a play is POSTed for a never-played track [then] the next playlist and /tracks reads carry it, [else stop]."""
    posted = client.post(
        f"/api/v1/tracks/{LATER}/plays",
        json={"play_id": "load-0003", "audible_s": 75.0, "deck": 1, "duration_ms": 200_000},
    )
    assert posted.status_code == 200, posted.text
    at = posted.json()["opendj_last_played_at"]
    assert at is not None
    assert _last_played(client.get("/api/v1/playlists/pl-lp").json()["tracks"])[LATER] == at
    listing = client.get("/api/v1/tracks", params={"limit": 50, "include_non_music": "true"}).json()
    assert _last_played(listing["items"])[LATER] == at


@pytest.mark.requirement("LIBUX-13845")
@pytest.mark.parametrize(
    ("imported", "logged", "latest"),
    [
        ("2026-01-02T00:00:00+00:00", NEWEST, NEWEST),
        ("2026-11-13T08:00:00+00:00", NEWEST, "2026-11-13T08:00:00+00:00"),
        (None, NEWEST, NEWEST),
        ("2026-01-02T00:00:00+00:00", None, "2026-01-02T00:00:00+00:00"),
        (None, None, None),
        ("2026-01-02", NEWEST, NEWEST),
    ],
    ids=["log-newer", "imported-newer", "log-only", "imported-only", "never", "naive-imported-loses"],
)
def test_latest_played_at_takes_the_later_play(imported: str | None, logged: str | None, latest: str | None) -> None:
    """[if] the imported and logged last plays are combined [then] the later one wins, a naive stamp loses, [else stop]."""
    assert latest_played_at(imported, logged) == latest
