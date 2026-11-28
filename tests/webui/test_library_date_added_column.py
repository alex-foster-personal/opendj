"""LIBUX-13803: the track table's Date Added column, served on every hydrated row (issue #9733).

- [if] a rekordbox track's row lacks its DateCreated day [then] Date Added shows the import day, [else stop].
- [if] a local-only track's row lacks its Open DJ created_at day [then] the column is blank, [else stop].
- [if] a track with no added timestamp carries a placeholder [then] the cell shows junk, [else stop].
- [if] GET /tracks, /tracks/index or /playlists/{id} drops date_added [then] agents cannot read it, [else stop].

The hidden-columns pref (date_added hidden by default, PUT-able) is proven in
tests/webui/test_ui_prefs_library_hidden_columns.py; the newest-first sort in
apps/webui/frontend/tests/unit/library-date-added-column.test.mjs.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.rb_vendor_pkg.track_rows import date_added_day
from apps.webui.server.sqlite_backend import SqliteBackend

FROM_REKORDBOX = "a" * 40  # imported Sat 14 Nov 2026, added to rekordbox Sun 3 Mar 2024
LOCAL_ONLY = "b" * 40  # added to Open DJ Fri 13 Nov 2026, no rekordbox row
UNDATED = "c" * 40  # no added timestamp anywhere
VENDOR_ID = "126790091"


def _make_master_plain_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "CREATE TABLE djmdContent (ID VARCHAR(255) PRIMARY KEY, FolderPath VARCHAR(255), "
            "ImagePath VARCHAR(255), AnalysisDataPath VARCHAR(255), Length INTEGER, "
            "Commnt VARCHAR(255), GenreID VARCHAR(255), DJPlayCount INTEGER DEFAULT 0, "
            "DateCreated VARCHAR(255), rb_local_deleted TINYINT(1) DEFAULT 0)"
        )
        conn.execute(
            "CREATE TABLE djmdGenre (ID VARCHAR(255) PRIMARY KEY, Name VARCHAR(255), "
            "rb_local_deleted TINYINT(1) DEFAULT 0)"
        )
        conn.execute(
            "INSERT INTO djmdContent (ID, FolderPath, Length, DateCreated) "
            "VALUES (?, '/music/a.mp3', 300, '2024-03-03')",
            (VENDOR_ID,),
        )
        conn.commit()
    finally:
        conn.close()


def _make_state_db(path: Path) -> None:
    conn = state_db.open_rw(path)
    try:
        for sid, title, created in (
            (FROM_REKORDBOX, "Harbor", "2026-11-14T09:30:00+00:00"),
            (LOCAL_ONLY, "Lumen", "2026-11-13T23:59:00+00:00"),
            (UNDATED, "Nest", ""),
        ):
            conn.execute(
                "INSERT INTO tracks (stable_id, stable_id_tier, title, file_path, created_at, updated_at) "
                "VALUES (?, 'inferred', ?, ?, ?, '2026-11-14')",
                (sid, title, f"/music/{sid[0]}.mp3", created),
            )
        conn.execute(
            "INSERT INTO track_vendor_ids (stable_id, vendor, vendor_id) VALUES (?, 'rekordbox', ?)",
            (FROM_REKORDBOX, VENDOR_ID),
        )
        conn.execute(
            "INSERT INTO playlists (playlist_id, name, vendor, vendor_pl_id, created_at, updated_at) "
            "VALUES ('pl-new', 'New', 'rekordbox', 'rb-pl-1', '2026-11-14', '2026-11-14')"
        )
        for position, sid in enumerate((FROM_REKORDBOX, LOCAL_ONLY, UNDATED)):
            conn.execute(
                "INSERT INTO playlist_memberships (playlist_id, stable_id, position) VALUES ('pl-new', ?, ?)",
                (sid, position),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    master_path = tmp_path / "master.plain.db"
    state_path = tmp_path / "state.db"
    _make_master_plain_db(master_path)
    _make_state_db(state_path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", master_path)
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


EXPECTED = {FROM_REKORDBOX: "2024-03-03", LOCAL_ONLY: "2026-11-13", UNDATED: None}


def _days(rows: list[dict]) -> dict[str, str | None]:
    return {row["stable_id"]: row["date_added"] for row in rows}


@pytest.mark.requirement("LIBUX-13803")
def test_playlist_rows_carry_the_added_day(client: TestClient) -> None:
    """[if] GET /playlists/{id} is read [then] rows carry rekordbox, Open DJ or null added days, [else stop]."""
    body = client.get("/api/v1/playlists/pl-new").json()
    assert _days(body["tracks"]) == EXPECTED


@pytest.mark.requirement("LIBUX-13803")
def test_collection_and_index_rows_carry_the_added_day(client: TestClient) -> None:
    """[if] GET /tracks or /tracks/index is read [then] each row carries the same added day, [else stop]."""
    listing = client.get("/api/v1/tracks", params={"limit": 50, "include_non_music": "true"})
    assert listing.status_code == 200, listing.text
    assert _days(listing.json()["items"]) == EXPECTED
    index = client.get("/api/v1/tracks/index", params={"include_non_music": "true"})
    assert index.status_code == 200, index.text
    assert _days(index.json()["items"]) == EXPECTED


@pytest.mark.requirement("LIBUX-13803")
@pytest.mark.parametrize(
    ("own", "rekordbox", "day"),
    [
        ("2026-11-14T09:30:00+00:00", "2024-03-03", "2024-03-03"),
        ("2023-01-02T00:00:00+00:00", "2024-03-03 10:00:00", "2023-01-02"),
        ("2026-11-13T23:59:00+00:00", None, "2026-11-13"),
        ("", "2024-03-03", "2024-03-03"),
        ("", None, None),
        ("not a date", "", None),
    ],
    ids=["rekordbox-earlier", "own-earlier", "own-only", "rekordbox-only", "neither", "unparseable"],
)
def test_date_added_day_takes_the_earlier_known_day(own: str, rekordbox: str | None, day: str | None) -> None:
    """[if] the two added stamps are combined [then] the cell is the earlier YYYY-MM-DD day or null, [else stop]."""
    assert date_added_day(own, rekordbox) == day
