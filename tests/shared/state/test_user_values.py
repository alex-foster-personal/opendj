"""Your own track field values never change imported or analysed data (issue #7880).

[if] a user sets a value [then] imported data stays unchanged, [else stop].
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from apps.shared.state import db as state_db
from apps.shared.state import library_org, user_values
from apps.shared.state.events import FakeEventBus
from apps.shared.state.writer import StateWriter

pytestmark = pytest.mark.requirement("LIBM-16964")

SESSION = "session-1"
TRACK = "track-1"


@pytest.fixture
def writer(tmp_path: Path) -> Iterator[StateWriter]:
    conn = state_db.open_rw(tmp_path / "state.db")
    (tmp_path / "machine-id").write_text("a" * 32, encoding="utf-8")
    state = StateWriter(conn, FakeEventBus(), actor="test")
    state.upsert_track(
        stable_id=TRACK,
        stable_id_tier="inferred",
        title="Imported Title",
        artists=["Imported Artist"],
        album=None,
        isrc=None,
        duration_ms=10_000,
        file_path=None,
    )
    stamp = "2026-11-25T10:00:00+00:00"
    state.set_field(TRACK, "bpm", 124.0, source="rekordbox", modified_at=stamp)
    state.set_field(TRACK, "comments", "imported comment", source="rekordbox", modified_at=stamp)
    state.set_field(TRACK, "genre", "House", source="rekordbox", modified_at=stamp)
    yield state
    state.close()
    conn.close()


def _stored(conn: sqlite3.Connection) -> tuple[object, ...]:
    track = tuple(conn.execute("SELECT * FROM tracks WHERE stable_id = ?", (TRACK,)).fetchone())
    fields = tuple(
        tuple(row)
        for row in conn.execute("SELECT * FROM track_fields WHERE stable_id = ? ORDER BY field_name", (TRACK,))
    )
    return track, fields


def _effective(conn: sqlite3.Connection, field_name: str) -> object:
    rows = conn.execute(
        "SELECT value_json FROM track_effective WHERE stable_id = ? AND field_name = ?",
        (TRACK, field_name),
    ).fetchall()
    assert len(rows) == 1, f"if track_effective serves {len(rows)} rows for {field_name} then broken"
    return json.loads(rows[0][0])


def _set(writer: StateWriter, field: str, value: object) -> library_org.WriteResult:
    return user_values.set_user_value(writer, SESSION, track_id=TRACK, field=field, value=value, set_by="tester")


def test_a_user_value_never_changes_imported_or_analysed_columns(writer: StateWriter) -> None:
    before = _stored(writer.raw_conn)
    for field, value in (
        ("bpm", 128),
        ("title", "My Title"),
        ("artist", "Me"),
        ("comment", "mine"),
        ("key", "8A"),
        ("genre", "Techno"),
        ("composer", "Someone"),
        ("label", "My Label"),
        ("year", 1999),
        ("energy", 7),
    ):
        _set(writer, field, value)
    assert _stored(writer.raw_conn) == before, "if a user value changes an imported or analysed column then broken"
    assert _effective(writer.raw_conn, "bpm") == 128.0
    assert _effective(writer.raw_conn, "title") == "My Title"
    assert _effective(writer.raw_conn, "artist") == ["Me"]
    assert _effective(writer.raw_conn, "comments") == "mine"


def test_reimport_writes_only_its_own_columns_and_the_user_value_stays(writer: StateWriter) -> None:
    _set(writer, "bpm", 128)
    _set(writer, "title", "My Title")
    writer.set_field(TRACK, "bpm", 126.0, source="rekordbox", modified_at="2026-11-25T11:00:00+00:00")
    writer.upsert_track(
        stable_id=TRACK,
        stable_id_tier="inferred",
        title="Re-imported Title",
        artists=["Imported Artist"],
        album=None,
        isrc=None,
        duration_ms=10_000,
        file_path=None,
    )
    conn = writer.raw_conn
    assert _effective(conn, "bpm") == 128.0, "if re-analysis overwrites a user value then broken"
    assert _effective(conn, "title") == "My Title", "if re-import overwrites a user value then broken"
    stored = conn.execute(
        "SELECT value_json FROM track_fields WHERE stable_id = ? AND field_name = 'bpm'", (TRACK,)
    ).fetchone()[0]
    assert json.loads(stored) == 126.0


def test_revert_restores_the_stored_value(writer: StateWriter) -> None:
    for field, value in (("bpm", 128), ("comment", "mine"), ("title", "Mine"), ("artist", ["A", "B"])):
        _set(writer, field, value)
    for field in ("bpm", "comment", "title", "artist"):
        assert user_values.revert_user_value(writer, SESSION, track_id=TRACK, field=field) is not None
    conn = writer.raw_conn
    assert _effective(conn, "bpm") == 124.0, "if deleting the row does not restore the stored value then broken"
    assert _effective(conn, "comments") == "imported comment"
    assert _effective(conn, "title") == "Imported Title"
    assert _effective(conn, "artist") == ["Imported Artist"]
    assert user_values.list_user_values(conn, TRACK) == []


def test_set_after_revert_revives_the_row(writer: StateWriter) -> None:
    _set(writer, "genre", "Techno")
    user_values.revert_user_value(writer, SESSION, track_id=TRACK, field="genre")
    _set(writer, "genre", "Disco")
    assert _effective(writer.raw_conn, "genre") == "Disco"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("rating", 5),
        ("tags", ["x"]),
        ("bpm", -1),
        ("bpm", 1000),
        ("bpm", True),
        ("year", 99),
        ("energy", 11),
        ("title", "  "),
        ("key", "H#"),
        ("artist", []),
    ],
)
def test_a_value_outside_the_rules_is_refused(writer: StateWriter, field: str, value: object) -> None:
    with pytest.raises(library_org.OrgError) as caught:
        _set(writer, field, value)
    assert caught.value.code == "VALIDATION", f"if {field}={value!r} is accepted then broken"
    assert user_values.list_user_values(writer.raw_conn) == []


def test_the_table_check_refuses_a_field_outside_the_list(writer: StateWriter) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        writer.raw_conn.execute(
            "INSERT INTO track_user_value(track_id, field, value_json, set_at, set_by, created_at, updated_at) "
            "VALUES (?, 'rating', '5', 'x', 'y', 'x', 'x')",
            (TRACK,),
        )


def test_an_unknown_track_or_missing_value_is_not_found(writer: StateWriter) -> None:
    with pytest.raises(library_org.OrgError) as unknown:
        user_values.set_user_value(writer, SESSION, track_id="nope", field="bpm", value=120, set_by="tester")
    assert unknown.value.code == "NOT_FOUND"
    with pytest.raises(library_org.OrgError) as missing:
        user_values.revert_user_value(writer, SESSION, track_id=TRACK, field="bpm")
    assert missing.value.code == "NOT_FOUND"


def test_the_journal_keeps_the_value_a_set_replaced(writer: StateWriter) -> None:
    _set(writer, "bpm", 128)
    _set(writer, "bpm", 130)
    before = json.loads(
        writer.raw_conn.execute(
            "SELECT before FROM undo_journal WHERE session_id = ? ORDER BY seq DESC LIMIT 1", (SESSION,)
        ).fetchone()[0]
    )
    assert before[0]["row"]["value_json"] == "128.0", "if the overwritten value is lost then broken"
    library_org.undo_last(writer, SESSION)
    assert _effective(writer.raw_conn, "bpm") == 128.0


def test_list_shows_the_value_a_revert_brings_back(writer: StateWriter) -> None:
    _set(writer, "bpm", 128)
    (row,) = user_values.list_user_values(writer.raw_conn, TRACK)
    assert row["field"] == "bpm"
    assert row["value"] == 128.0
    assert row["stored_value"] == 124.0
    assert user_values.user_values_for(writer.raw_conn, [TRACK]) == {TRACK: {"bpm": 128.0}}


def test_physical_delete_also_restores_the_stored_value(writer: StateWriter) -> None:
    _set(writer, "title", "Mine")
    writer.raw_conn.execute("DELETE FROM track_user_value WHERE track_id = ? AND field = 'title'", (TRACK,))
    assert _effective(writer.raw_conn, "title") == "Imported Title"


def test_user_writes_emit_durable_field_scoped_events(writer: StateWriter) -> None:
    _set(writer, "comment", "Mine")
    user_values.revert_user_value(writer, SESSION, track_id=TRACK, field="comment")
    rows = writer.raw_conn.execute(
        "SELECT kind, payload_json FROM events WHERE kind LIKE 'track.user_value.%' ORDER BY id"
    ).fetchall()
    assert [(kind, json.loads(payload)["changed_fields"]) for kind, payload in rows] == [
        ("track.user_value.set", ["comments"]),
        ("track.user_value.revert", ["comments"]),
    ]
    events = [event for event in writer.bus.events if event.kind.startswith("track.user_value.")]
    assert [event.kind for event in events] == [kind for kind, _payload in rows]


def test_rollback_removes_the_user_row_journal_and_event(writer: StateWriter) -> None:
    before = len(writer.bus.events)
    with writer.transaction(commit=False):
        _set(writer, "bpm", 140)
    assert user_values.list_user_values(writer.raw_conn, TRACK) == []
    assert writer.raw_conn.execute("SELECT COUNT(*) FROM undo_journal").fetchone()[0] == 0
    assert (
        writer.raw_conn.execute("SELECT COUNT(*) FROM events WHERE kind LIKE 'track.user_value.%'").fetchone()[0] == 0
    )
    assert len(writer.bus.events) == before
