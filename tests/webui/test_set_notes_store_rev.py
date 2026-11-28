"""Store-layer set-notes revision return (issue #9299).

[if] a peer writes during save_set_note [then] the caller keeps its body and rev, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from apps.set_notes import store
from apps.set_notes.store import Geometry, StaleRevision, load_set_note, open_set_notes, save_set_note
from tests.webui.set_notes_test_db import init_empty_state_db

pytestmark = pytest.mark.requirement("SETNOTE-6340c")


def test_save_set_note_returns_this_write_when_peer_updates_before_readback(tmp_path: Path) -> None:
    """[if] a second writer lands after save [then] the return is this write, next save is stale, [else stop]."""
    db = tmp_path / "state.db"
    init_empty_state_db(db)

    seed = open_set_notes(db)
    try:
        save_set_note(
            seed,
            "scratch",
            "seed",
            Geometry(x=0, y=0, w=100, h=100),
            True,
            base_rev=0,
        )
    finally:
        seed.close()

    geom_a = Geometry(x=10, y=20, w=300, h=200)
    geom_b = Geometry(x=11, y=21, w=301, h=201)

    conn1 = open_set_notes(db)
    try:
        returned = save_set_note(conn1, "scratch", "A", geom_a, True, base_rev=1)
        assert returned.body_md == "A"
        assert returned.rev == 2
        assert returned.visible is True
        assert returned.geometry.x == geom_a.x

        conn2 = open_set_notes(db)
        try:
            save_set_note(conn2, "scratch", "B", geom_b, False, base_rev=2)
        finally:
            conn2.close()

        with pytest.raises(StaleRevision) as excinfo:
            save_set_note(conn1, "scratch", "A-again", geom_a, True, base_rev=2)
        assert excinfo.value.current_rev == 3

        on_disk = load_set_note(conn1, "scratch")
        assert on_disk.body_md == "B"
        assert on_disk.rev == 3
        assert on_disk.visible is False
    finally:
        conn1.close()


def test_save_set_note_return_geometry_does_not_alias_input(tmp_path: Path) -> None:
    """[if] save_set_note succeeds [then] mutating input geometry leaves return unchanged, [else stop]."""
    db = tmp_path / "state.db"
    init_empty_state_db(db)
    conn = open_set_notes(db)
    try:
        geom = Geometry(x=1, y=2, w=3, h=4)
        returned = save_set_note(conn, "scratch", "body", geom, True, base_rev=0)
        geom.x = 99
        assert returned.geometry.x == 1
    finally:
        conn.close()


def test_save_set_note_returns_this_write_when_peer_commits_before_it_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a peer commits between connection 1's write and its return [then] the return is still A at rev 2, [else stop]."""
    db = tmp_path / "state.db"
    init_empty_state_db(db)
    seed = open_set_notes(db)
    try:
        save_set_note(seed, "scratch", "seed", Geometry(x=0, y=0, w=100, h=100), True, base_rev=0)
    finally:
        seed.close()

    geom_a = Geometry(x=10, y=20, w=300, h=200)
    geom_b = Geometry(x=11, y=21, w=301, h=201)
    real_write_unit = store.state_db.write_unit
    peer_started: list[bool] = []
    peer_wrote: list[int] = []

    @contextmanager
    def write_unit_then_peer(conn, savepoint, **kwargs) -> Iterator[object]:  # noqa: ANN001
        with real_write_unit(conn, savepoint, **kwargs) as unit:
            yield unit
        if peer_started:
            return
        peer_started.append(True)
        # Connection 1's write unit has committed; connection 2 lands before save_set_note returns.
        conn2 = open_set_notes(db)
        try:
            peer_wrote.append(save_set_note(conn2, "scratch", "B", geom_b, False, base_rev=2).rev)
        finally:
            conn2.close()

    monkeypatch.setattr(store.state_db, "write_unit", write_unit_then_peer)
    conn1 = open_set_notes(db)
    try:
        returned = save_set_note(conn1, "scratch", "A", geom_a, True, base_rev=1)
        monkeypatch.undo()
        assert peer_wrote == [3]
        assert (returned.body_md, returned.rev, returned.visible) == ("A", 2, True)
        assert returned.geometry.x == geom_a.x

        with pytest.raises(StaleRevision) as excinfo:
            save_set_note(conn1, "scratch", "A-again", geom_a, True, base_rev=returned.rev)
        assert excinfo.value.current_rev == 3
        assert load_set_note(conn1, "scratch").body_md == "B"
    finally:
        conn1.close()
