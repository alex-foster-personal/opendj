"""Smartlist create, update and delete append one ``events`` row each, through StateWriter (#9670).

Regression lines:
  - if create, update_rule, delete or delete_by_name changes a smartlist without one events row then broken
  - if the events row is not in the same transaction as the change then broken
  - if a delete that matches nothing appends an event then broken
  - if update_rule still issues its own BEGIN IMMEDIATE / COMMIT then broken
"""

from __future__ import annotations

import json
import sqlite3

import pytest

from apps.smartlists.repo import SmartlistRevisionConflict, SmartlistsRepo, smartlist_revision


def _rule() -> dict:
    return {"field": "bpm", "op": ">=", "value": 120}


def _events(conn: sqlite3.Connection) -> list[tuple[str, dict]]:
    rows = conn.execute("SELECT kind, payload_json FROM events WHERE kind LIKE 'smartlist.%' ORDER BY id").fetchall()
    return [(kind, json.loads(payload)) for kind, payload in rows]


def _db_path(conn: sqlite3.Connection) -> str:
    return next(row[2] for row in conn.execute("PRAGMA database_list") if row[1] == "main")


def _durable_events(conn: sqlite3.Connection, after: int = 0) -> list[tuple[int, str, dict]]:
    reader = sqlite3.connect(_db_path(conn))
    try:
        rows = reader.execute("SELECT id, kind, payload_json FROM events WHERE id > ? ORDER BY id", (after,)).fetchall()
        return [(event_id, kind, json.loads(payload)) for event_id, kind, payload in rows]
    finally:
        reader.close()


def _stored_row(conn: sqlite3.Connection, smartlist_id: str) -> tuple:
    reader = sqlite3.connect(_db_path(conn))
    try:
        return reader.execute("SELECT * FROM smartlists WHERE id=?", (smartlist_id,)).fetchone()
    finally:
        reader.close()


@pytest.mark.requirement("STATE-16715")
def test_create_appends_one_create_event(smartlists_repo: SmartlistsRepo) -> None:
    """[if] a smartlist is created [then] exactly one smartlist.create event names it, [else stop]."""
    row = smartlists_repo.create("Peak", _rule())
    events = _durable_events(smartlists_repo.conn)
    assert len(events) == 1
    assert events[0][0] > 0
    assert events[0][1:] == ("smartlist.create", {"id": row.id, "name": "Peak"})


@pytest.mark.requirement("STATE-16715")
def test_update_appends_one_update_event(smartlists_repo: SmartlistsRepo) -> None:
    """[if] a rule is replaced [then] exactly one smartlist.update event follows the create, [else stop]."""
    row = smartlists_repo.create("Peak", _rule())
    smartlists_repo.update_rule(row.id, _rule(), expected_revision=smartlist_revision(row), name="Peak 2")
    assert _events(smartlists_repo.conn)[1:] == [("smartlist.update", {"id": row.id, "name": "Peak 2"})]


@pytest.mark.requirement("STATE-16715")
def test_a_stale_update_appends_no_event(smartlists_repo: SmartlistsRepo) -> None:
    """[if] an update loses the revision check [then] no update event is written, [else stop]."""
    row = smartlists_repo.create("Peak", _rule())
    before = _stored_row(smartlists_repo.conn, row.id)
    cursor = _durable_events(smartlists_repo.conn)[-1][0]
    with pytest.raises(SmartlistRevisionConflict) as exc_info:
        smartlists_repo.update_rule(row.id, _rule(), expected_revision="stale", name="Rejected")
    assert exc_info.value.current == row
    assert exc_info.value.current_revision == smartlist_revision(row)
    assert _stored_row(smartlists_repo.conn, row.id) == before
    assert _durable_events(smartlists_repo.conn, cursor) == []


@pytest.mark.parametrize("by_name", [False, True])
def test_delete_appends_one_delete_event(smartlists_repo: SmartlistsRepo, by_name: bool) -> None:
    """[if] a smartlist is deleted by id or name [then] exactly one smartlist.delete event names it, [else stop]."""
    row = smartlists_repo.create("Peak", _rule())
    assert smartlists_repo.delete_by_name("Peak") if by_name else smartlists_repo.delete(row.id)
    assert _events(smartlists_repo.conn)[1:] == [("smartlist.delete", {"id": row.id, "name": "Peak"})]


def test_a_delete_that_matches_nothing_appends_no_event(smartlists_repo: SmartlistsRepo) -> None:
    """[if] a delete finds no live smartlist [then] it appends no event, [else stop]."""
    assert smartlists_repo.delete("no-such-id") is False
    assert smartlists_repo.delete_by_name("no such name") is False
    assert _events(smartlists_repo.conn) == []


def test_the_event_rolls_back_with_a_failed_update(
    smartlists_repo: SmartlistsRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the update's readback fails [then] neither the change nor its event persists, [else stop]."""
    row = smartlists_repo.create("Peak", _rule())
    original_get = smartlists_repo.get_by_id
    calls = 0

    def fail_second_read(smartlist_id: str):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected")
        return original_get(smartlist_id)

    monkeypatch.setattr(smartlists_repo, "get_by_id", fail_second_read)
    with pytest.raises(RuntimeError, match="injected"):
        smartlists_repo.update_rule(row.id, _rule(), expected_revision=smartlist_revision(row))
    assert [kind for kind, _ in _events(smartlists_repo.conn)] == ["smartlist.create"]


@pytest.mark.requirement("STATE-16715")
def test_update_rule_issues_no_hand_rolled_commit(smartlists_repo: SmartlistsRepo) -> None:
    """[if] update_rule runs [then] the writer commits after event insertion, [else stop]."""
    row = smartlists_repo.create("Peak", _rule())
    statements: list[str] = []
    smartlists_repo.conn.set_trace_callback(statements.append)
    smartlists_repo.update_rule(row.id, _rule(), expected_revision=smartlist_revision(row))
    smartlists_repo.conn.set_trace_callback(None)
    event_at = next(i for i, s in enumerate(statements) if s.startswith("INSERT INTO events"))
    commit_at = max(i for i, s in enumerate(statements) if s.startswith(("COMMIT", "RELEASE")))
    assert event_at < commit_at


@pytest.mark.requirement("STATE-16715")
def test_cursor_reads_committed_update_and_soft_delete(smartlists_repo: SmartlistsRepo) -> None:
    """[if] a list changes then is deleted [then] its cursor exposes both events, [else stop]."""
    row = smartlists_repo.create("Peak", _rule())
    cursor = _durable_events(smartlists_repo.conn)[-1][0]
    rule = {**_rule(), "value": 130}
    updated = smartlists_repo.update_rule(row.id, rule, expected_revision=smartlist_revision(row), name="Peak 2")
    assert updated.rule == rule
    assert smartlists_repo.delete(row.id)

    events = _durable_events(smartlists_repo.conn, cursor)
    assert [(kind, payload) for _, kind, payload in events] == [
        ("smartlist.update", {"id": row.id, "name": "Peak 2"}),
        ("smartlist.delete", {"id": row.id, "name": "Peak 2"}),
    ]
    assert cursor < events[0][0] < events[1][0]
    reader = sqlite3.connect(_db_path(smartlists_repo.conn))
    try:
        name, deleted_at = reader.execute("SELECT name, deleted_at FROM smartlists WHERE id=?", (row.id,)).fetchone()
    finally:
        reader.close()
    assert name == f"Peak 2::__deleted__{row.id}"
    assert deleted_at is not None
    assert smartlists_repo.get_by_id(row.id) is None
    assert list(smartlists_repo.list_all()) == []


@pytest.mark.requirement("STATE-16715")
def test_event_insert_failure_rolls_back_row(smartlists_repo: SmartlistsRepo) -> None:
    """[if] event insertion fails [then] the row mutation also rolls back, [else stop]."""
    row = smartlists_repo.create("Peak", _rule())
    before = _stored_row(smartlists_repo.conn, row.id)
    cursor = _durable_events(smartlists_repo.conn)[-1][0]
    smartlists_repo.conn.execute(
        "CREATE TEMP TRIGGER reject_event BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT, 'event rejected'); END"
    )
    try:
        with pytest.raises(sqlite3.IntegrityError, match="event rejected"):
            smartlists_repo.update_rule(
                row.id, {**_rule(), "value": 130}, expected_revision=smartlist_revision(row), name="Rejected"
            )
        assert _stored_row(smartlists_repo.conn, row.id) == before
        assert _durable_events(smartlists_repo.conn, cursor) == []
    finally:
        smartlists_repo.conn.execute("DROP TRIGGER reject_event")
