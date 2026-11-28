"""Store-layer tests for playlist sets (SET-05).

[if] a set is performed or practiced [then] play_count and runs update correctly, [else stop].
[if] playlist_sets store semantics drift from SET-05 [then] fail, [else stop].
"""

from __future__ import annotations

import sqlite3

import pytest

from apps.shared.play_orders import add_entry, create_play_order
from apps.shared.playlist_sets import (
    create_component,
    create_playlist_set,
    list_playlist_sets,
    load_playlist_set,
    load_run_entries,
    record_run,
    remove_set_entry,
)
from apps.shared.playlist_sets.schema import SCHEMA_VERSION, apply_playlist_set_migrations
from tests.shared.playlist_sets.conftest import seed_playlist_and_tracks

pytestmark = pytest.mark.requirement("SET-05")


def test_list_several_sets(ps_conn: sqlite3.Connection) -> None:
    """[if] a playlist holds several sets [then] both names and play_count==0."""
    create_playlist_set(ps_conn, "pl1", "AtlantisParty")
    create_playlist_set(ps_conn, "pl1", "Warmup")
    sets = list_playlist_sets(ps_conn, "pl1")
    assert {s.name for s in sets} == {"AtlantisParty", "Warmup"}
    assert all(s.play_count == 0 for s in sets)


def test_performance_increments_without_mutating_membership(
    ps_conn_with_memberships: sqlite3.Connection,
) -> None:
    """[if] a set is performed [then] play_count is 1 and memberships unchanged."""
    conn = ps_conn_with_memberships
    seed_playlist_and_tracks(conn, "pl1", ["t-a", "t-b"])
    conn.executemany(
        "INSERT INTO playlist_memberships(playlist_id, stable_id, position) VALUES (?, ?, ?)",
        [("pl1", "t-a", 0), ("pl1", "t-b", 1)],
    )
    before = conn.execute(
        "SELECT playlist_id, stable_id, position FROM playlist_memberships WHERE playlist_id=? ORDER BY position",
        ("pl1",),
    ).fetchall()
    po_count_before = conn.execute("SELECT COUNT(*) FROM play_orders").fetchone()[0]
    set_id = create_playlist_set(conn, "pl1", "Gig")
    record_run(conn, set_id, "performance")
    ps = load_playlist_set(conn, set_id)
    after = conn.execute(
        "SELECT playlist_id, stable_id, position FROM playlist_memberships WHERE playlist_id=? ORDER BY position",
        ("pl1",),
    ).fetchall()
    po_count_after = conn.execute("SELECT COUNT(*) FROM play_orders").fetchone()[0]
    assert ps.play_count == 1
    assert before == after
    assert po_count_before == po_count_after


def test_practice_then_performance(
    ps_conn: sqlite3.Connection,
) -> None:
    """[if] the user is practicing [then] practice run exists and play_count stays 0."""
    set_id = create_playlist_set(ps_conn, "pl1", "PracticeSet")
    record_run(ps_conn, set_id, "practice")
    ps = load_playlist_set(ps_conn, set_id, include_runs=True)
    assert ps.play_count == 0
    assert len(ps.runs) == 1
    assert ps.runs[0].kind == "practice"
    record_run(ps_conn, set_id, "performance")
    ps = load_playlist_set(ps_conn, set_id, include_runs=True)
    assert ps.play_count == 1
    assert [r.kind for r in ps.runs] == ["practice", "performance"]


def test_create_from_play_order_snapshot_is_independent(
    ps_conn_with_memberships: sqlite3.Connection,
) -> None:
    conn = ps_conn_with_memberships
    seed_playlist_and_tracks(conn, "pl1", ["t-a", "t-b"])
    conn.executemany(
        "INSERT INTO playlist_memberships(playlist_id, stable_id, position) VALUES (?, ?, ?)",
        [("pl1", "t-a", 0), ("pl1", "t-b", 1)],
    )
    po_id = create_play_order(conn, "pl1", "peak")
    add_entry(conn, po_id, "t-a", 0)
    add_entry(conn, po_id, "t-b", 1)
    set_id = create_playlist_set(conn, "pl1", "FromOrder", from_play_order="peak")
    before = [e.stable_id for e in load_playlist_set(conn, set_id).entries]
    add_entry(conn, po_id, "t-c", 2)
    after = [e.stable_id for e in load_playlist_set(conn, set_id).entries]
    assert before == ["t-a", "t-b"]
    assert after == before


def test_migrations_idempotent(ps_conn: sqlite3.Connection) -> None:
    assert apply_playlist_set_migrations(ps_conn) == SCHEMA_VERSION
    assert apply_playlist_set_migrations(ps_conn) == SCHEMA_VERSION
    tables = {r[0] for r in ps_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert "playlist_sets" in tables
    assert "play_orders" in tables


@pytest.mark.requirement("SET-16223")
def test_remove_middle_entry_renumbers_without_touching_history(
    ps_conn_with_memberships: sqlite3.Connection,
) -> None:
    """[if] a set has three entries [then] remove middle renumbers and history stays."""
    conn = ps_conn_with_memberships
    seed_playlist_and_tracks(conn, "pl1", ["t-a", "t-b", "t-c"])
    conn.executemany(
        "INSERT INTO playlist_memberships(playlist_id, stable_id, position) VALUES (?, ?, ?)",
        [("pl1", "t-a", 0), ("pl1", "t-b", 1), ("pl1", "t-c", 2)],
    )
    set_id = create_playlist_set(conn, "pl1", "Triple")
    before_memberships = conn.execute(
        "SELECT stable_id, position FROM playlist_memberships WHERE playlist_id=? ORDER BY position",
        ("pl1",),
    ).fetchall()
    record_run(conn, set_id, "performance")
    ps_before = load_playlist_set(conn, set_id, include_runs=True)
    run_id = ps_before.runs[0].id
    frozen_before = load_run_entries(conn, run_id)
    updated_at_before = ps_before.updated_at
    ps = remove_set_entry(conn, set_id, 1)
    assert [e.stable_id for e in ps.entries] == ["t-a", "t-c"]
    assert [e.position for e in ps.entries] == [0, 1]
    assert ps.updated_at != updated_at_before
    after_memberships = conn.execute(
        "SELECT stable_id, position FROM playlist_memberships WHERE playlist_id=? ORDER BY position",
        ("pl1",),
    ).fetchall()
    assert before_memberships == after_memberships
    assert load_run_entries(conn, run_id) == frozen_before


@pytest.mark.requirement("SET-16223")
def test_remove_last_entry_refused(ps_conn_with_memberships: sqlite3.Connection) -> None:
    """[if] only one snapshot entry remains [then] ValueError, [else stop]."""
    conn = ps_conn_with_memberships
    seed_playlist_and_tracks(conn, "pl1", ["t-a"])
    conn.execute(
        "INSERT INTO playlist_memberships(playlist_id, stable_id, position) VALUES (?, ?, ?)",
        ("pl1", "t-a", 0),
    )
    set_id = create_playlist_set(conn, "pl1", "Solo")
    with pytest.raises(ValueError, match="at least one"):
        remove_set_entry(conn, set_id, 0)


@pytest.mark.requirement("SET-16223")
def test_remove_unknown_position_lookup_error(
    ps_conn_with_memberships: sqlite3.Connection,
) -> None:
    """[if] position is absent on the set [then] LookupError, [else stop]."""
    conn = ps_conn_with_memberships
    seed_playlist_and_tracks(conn, "pl1", ["t-a", "t-b"])
    conn.executemany(
        "INSERT INTO playlist_memberships(playlist_id, stable_id, position) VALUES (?, ?, ?)",
        [("pl1", "t-a", 0), ("pl1", "t-b", 1)],
    )
    set_id = create_playlist_set(conn, "pl1", "Gap")
    with pytest.raises(LookupError):
        remove_set_entry(conn, set_id, 99)


@pytest.mark.requirement("SET-16223")
def test_remove_entry_isolated_per_set(
    ps_conn_with_memberships: sqlite3.Connection,
) -> None:
    """[if] two sets share a playlist [then] remove on one leaves the other."""
    conn = ps_conn_with_memberships
    seed_playlist_and_tracks(conn, "pl1", ["t-a", "t-b"])
    conn.executemany(
        "INSERT INTO playlist_memberships(playlist_id, stable_id, position) VALUES (?, ?, ?)",
        [("pl1", "t-a", 0), ("pl1", "t-b", 1)],
    )
    set_a = create_playlist_set(conn, "pl1", "A")
    set_b = create_playlist_set(conn, "pl1", "B")
    remove_set_entry(conn, set_a, 0)
    ps_b = load_playlist_set(conn, set_b)
    assert [e.stable_id for e in ps_b.entries] == ["t-a", "t-b"]


@pytest.mark.requirement("SET-16223")
def test_remove_entry_refuses_route_backed_set(ps_conn: sqlite3.Connection) -> None:
    """[if] the set has a route [then] ValueError, [else stop]."""
    cid = create_component(ps_conn, "pl1", "Main", "main", ["t-a"])
    set_id = create_playlist_set(ps_conn, "pl1", "Route", parts=[cid])
    with pytest.raises(ValueError, match="route"):
        remove_set_entry(ps_conn, set_id, 0)
