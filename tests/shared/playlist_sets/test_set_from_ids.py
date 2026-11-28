"""A set made from, and reordered to, an ordered list of track stable_ids (SET-16245).

[if] create_playlist_set gets stable_ids [then] the snapshot is exactly that order, [else stop].
[if] replace_set_entries gets a new order [then] the set plays it and the old order comes back for undo, [else stop].
[if] an id is not a live member of the playlist, repeats, or the list is empty [then] the call fails and nothing is written, [else stop].
"""

from __future__ import annotations

import sqlite3

import pytest

from apps.shared.playlist_sets import (
    create_component,
    create_playlist_set,
    list_playlist_sets,
    load_playlist_set,
    replace_set_entries,
)
from tests.shared.playlist_sets.conftest import seed_playlist_and_tracks, seed_playlist_membership

pytestmark = pytest.mark.requirement("SET-16245")

IDS = ["t-a", "t-b", "t-c", "t-d"]


@pytest.fixture
def conn(ps_conn_with_memberships: sqlite3.Connection) -> sqlite3.Connection:
    seed_playlist_and_tracks(ps_conn_with_memberships, "pl1", [*IDS, "t-gone"])
    for position, stable_id in enumerate(IDS):
        seed_playlist_membership(ps_conn_with_memberships, "pl1", stable_id, position)
    seed_playlist_membership(ps_conn_with_memberships, "pl1", "t-gone", 4, deleted_at="2026-11-18T00:00:00Z")
    return ps_conn_with_memberships


def _order(conn: sqlite3.Connection, set_id: int) -> list[str]:
    return [e.stable_id for e in load_playlist_set(conn, set_id).entries]


def test_create_from_ids_keeps_the_given_order(conn: sqlite3.Connection) -> None:
    """[if] a set is made from c, a, d [then] its entries are c, a, d at positions 0..2, [else stop]."""
    set_id = create_playlist_set(conn, "pl1", "Warmup", stable_ids=["t-c", "t-a", "t-d"])
    ps = load_playlist_set(conn, set_id)
    assert [(e.stable_id, e.position) for e in ps.entries] == [("t-c", 0), ("t-a", 1), ("t-d", 2)]
    assert ps.parts == []


@pytest.mark.parametrize(
    ("stable_ids", "error", "needle"),
    [
        (["t-a", "t-nope"], LookupError, "t-nope"),
        (["t-a", "t-gone"], LookupError, "t-gone"),
        (["t-a", "t-a"], ValueError, "t-a"),
        ([], ValueError, "at least one"),
    ],
)
def test_create_from_bad_ids_fails_and_writes_nothing(
    conn: sqlite3.Connection, stable_ids: list[str], error: type[Exception], needle: str
) -> None:
    """[if] an id is unknown, removed, repeated, or the list is empty [then] the call raises naming it and no set exists, [else stop]."""
    with pytest.raises(error, match=needle):
        create_playlist_set(conn, "pl1", "Warmup", stable_ids=stable_ids)
    assert list_playlist_sets(conn, "pl1") == []


def test_ids_and_another_source_are_refused_together(conn: sqlite3.Connection) -> None:
    """[if] stable_ids comes with from_play_order or parts [then] the call is refused, [else stop]."""
    with pytest.raises(ValueError, match="only one of"):
        create_playlist_set(conn, "pl1", "Warmup", stable_ids=["t-a"], from_play_order="po")
    with pytest.raises(ValueError, match="only one of"):
        create_playlist_set(conn, "pl1", "Warmup", stable_ids=["t-a"], parts=[1])


def test_replace_reorders_and_returns_the_previous_order(conn: sqlite3.Connection) -> None:
    """[if] a set's entries are replaced with d, b [then] it plays d, b and the call answers the old a, b, c, [else stop]."""
    set_id = create_playlist_set(conn, "pl1", "Warmup", stable_ids=["t-a", "t-b", "t-c"])
    updated, previous = replace_set_entries(conn, set_id, ["t-d", "t-b"])
    assert [e.stable_id for e in updated.entries] == ["t-d", "t-b"]
    assert previous == ["t-a", "t-b", "t-c"]
    undone, _ = replace_set_entries(conn, set_id, previous)
    assert [e.stable_id for e in undone.entries] == ["t-a", "t-b", "t-c"]


def test_replace_with_an_unknown_id_keeps_the_old_order(conn: sqlite3.Connection) -> None:
    """[if] a replace names an id outside the playlist [then] it raises and the set keeps its order, [else stop]."""
    set_id = create_playlist_set(conn, "pl1", "Warmup", stable_ids=["t-a", "t-b"])
    with pytest.raises(LookupError, match="t-zzz"):
        replace_set_entries(conn, set_id, ["t-b", "t-zzz"])
    assert _order(conn, set_id) == ["t-a", "t-b"]


def test_replace_refuses_a_route_set(conn: sqlite3.Connection) -> None:
    """[if] the set is a route of components [then] replacing its entries is refused, [else stop]."""
    component_id = create_component(conn, "pl1", "Opener", "opener", ["t-a"])
    set_id = create_playlist_set(conn, "pl1", "Route", parts=[component_id])
    with pytest.raises(ValueError, match="route"):
        replace_set_entries(conn, set_id, ["t-a"])
