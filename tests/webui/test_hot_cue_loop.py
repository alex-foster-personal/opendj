"""Loop hot cues (HOTCUE-LOOP-01): a hot cue saved while a loop plays stores the loop.

[if] a hot cue is saved with a loop end [then] it stays a loop hot cue, [else stop].

rekordbox/CDJ behaviour, mimicked: a hot cue set during an active loop keeps
the loop's start and end, shows in the loop colour and re-engages the loop
when pressed. This file covers the store, the HTTP surface, the CLI verb and
the rekordbox round trip; the deck side is
``apps/webui/frontend/tests/unit/hot-cue-loop.test.mjs``.

Regression one-liners:
  - if saving a hot cue with out_ms stores a point cue (no end) then broken
  - if a stored loop hot cue loses its end on reload then broken
  - if a loop end at or before its start, or past the track, is accepted then broken
  - if `opendj hot_cue_save ... out_ms=N` cannot send the loop end then broken
  - if a rekordbox hot loop (Kind 1-8 with OutMsec) loses its end on import or export then broken
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.opendj_cli.verbs import parse_invocation
from apps.shared.normalised import NormalisedCue
from apps.shared.state import cue_store
from apps.shared.state.ingest import rekordbox as rb_ingest
from tests.webui.test_own_cue_store import LOCAL, _save, _slots, _stored, client, paths  # noqa: F401  # fixtures

pytestmark = [pytest.mark.requirement("HOTCUE-LOOP-01")]


def _write_sink() -> tuple[list[dict[str, Any]], cue_store.WriteBlob]:
    blobs: list[dict[str, Any]] = []
    return blobs, blobs.append


def _empty(stable_id: str = "t" * 40) -> cue_store.StoredCues:
    return cue_store.StoredCues(stable_id=stable_id, cues=[], generations={}, reversals={}, source=None)


# ----- store ------------------------------------------------------------------


def test_store_save_with_out_ms_is_a_loop_hot_cue() -> None:
    state = _empty()
    blobs, write = _write_sink()
    rev = cue_store.hot_cue_slots(state)[0]["revision"]
    result = cue_store.save_hot_cue(
        state,
        "A",
        10_000,
        out_ms=12_000,
        expected_revision=rev,
        comment=None,
        color_table_index=None,
        duration_ms=None,
        write=write,
    )
    assert (result["cue"]["in_ms"], result["cue"]["out_ms"], result["cue"]["is_loop"]) == (10_000, 12_000, True)
    assert blobs[-1]["cues"][0]["out_ms"] == 12_000


def test_store_save_without_out_ms_stays_a_point_cue() -> None:
    state = _empty()
    _blobs, write = _write_sink()
    rev = cue_store.hot_cue_slots(state)[0]["revision"]
    result = cue_store.save_hot_cue(
        state,
        "A",
        10_000,
        expected_revision=rev,
        comment=None,
        color_table_index=None,
        duration_ms=None,
        write=write,
    )
    assert (result["cue"]["out_ms"], result["cue"]["is_loop"]) == (None, False)


@pytest.mark.parametrize("out_ms", [10_000, 9_000])
def test_store_refuses_a_loop_end_not_after_its_start(out_ms: int) -> None:
    state = _empty()
    _blobs, write = _write_sink()
    rev = cue_store.hot_cue_slots(state)[0]["revision"]
    with pytest.raises(cue_store.CueStoreError) as raised:
        cue_store.save_hot_cue(
            state,
            "A",
            10_000,
            out_ms=out_ms,
            expected_revision=rev,
            comment=None,
            color_table_index=None,
            duration_ms=None,
            write=write,
        )
    assert (raised.value.status, raised.value.code) == (422, "INVALID_LOOP_END")


# ----- HTTP -------------------------------------------------------------------


def test_http_save_loop_hot_cue_persists_and_reloads(client: TestClient, paths) -> None:  # noqa: F811
    saved = _save(client, LOCAL, "A", 30_000, out_ms=31_875)
    assert saved.status_code == 200, saved.text
    assert saved.json()["cue"]["is_loop"] is True
    # "Reload": a fresh read of the stored row and of the slot list.
    cue = _slots(client, LOCAL)["A"]["cue"]
    assert (cue["in_ms"], cue["out_ms"], cue["is_loop"]) == (30_000, 31_875, True)
    blob, _source = _stored(paths.state, LOCAL)
    assert blob["cues"][0]["out_ms"] == 31_875


def test_http_loop_end_past_the_track_is_refused(client: TestClient) -> None:  # noqa: F811
    beyond = _save(client, LOCAL, "A", 239_000, out_ms=240_001)
    assert beyond.status_code == 422
    assert beyond.json()["detail"]["code"] == "INVALID_LOOP_END"


def test_http_resave_without_out_ms_turns_the_slot_back_into_a_point_cue(client: TestClient) -> None:  # noqa: F811
    assert _save(client, LOCAL, "B", 5_000, out_ms=7_000).status_code == 200
    assert _save(client, LOCAL, "B", 5_000).status_code == 200
    cue = _slots(client, LOCAL)["B"]["cue"]
    assert (cue["out_ms"], cue["is_loop"]) == (None, False)


# ----- CLI / MCP verb ---------------------------------------------------------


def test_cli_hot_cue_save_carries_out_ms() -> None:
    invocation = parse_invocation(["hot_cue_save", "1", "A", "30000", "rev", "out_ms=31875"])
    assert invocation.command["out_ms"] == 31875
    assert invocation.command["in_ms"] == 30000
    plain = parse_invocation(["hot_cue_save", "1", "A", "30000", "rev"])
    assert "out_ms" not in plain.command


# ----- rekordbox round trip ---------------------------------------------------


def test_rekordbox_hot_loop_imports_with_its_end() -> None:
    class Row:
        ContentID, Kind, InMsec, OutMsec, ActiveLoop = "7", 2, 1_000, 3_000, 0
        rb_local_deleted, BeatLoopSize, ColorTableIndex, Comment = 0, None, None, None

    class Db:
        def get_cue(self):
            return [Row()]

    (cue,) = rb_ingest._rb_cues_by_content(Db())["7"]
    assert (cue["kind"], cue["slot"], cue["in_ms"], cue["out_ms"]) == ("hot_cue", "B", 1_000, 3_000)


@pytest.mark.rekordbox_writeback  # exercises write_cues on a fake handle only
def test_rekordbox_export_writes_a_hot_loop_end() -> None:
    from apps.sync.rb_writer import write_cues

    class Cue:
        def __init__(self, **fields: Any) -> None:
            self.OutMsec = self.OutFrame = None
            self.ActiveLoop = False
            self.__dict__.update(fields)

    class Content:
        UUID = "uuid-1"

        def one(self) -> Content:
            return self

    class Db:
        def __init__(self) -> None:
            self.cues: list[Cue] = []

        def get_cue(self, ContentID=None):
            return list(self.cues)

        def get_content(self, ID=None):
            return Content()

        def create_cue(self, **fields: Any) -> Cue:
            self.cues.append(Cue(**fields))
            return self.cues[-1]

        def commit(self) -> None:
            pass

        def rollback(self) -> None:
            pass

    db = Db()
    write_cues(db, "1", [NormalisedCue(position_msec=1_000, kind="hot", index=1, loop_length_msec=2_000)])
    (row,) = db.cues
    assert (row.Kind, row.InMsec, row.OutMsec) == (2, 1_000, 3_000)
    # A hot loop is not rekordbox's "active" memory loop.
    assert not row.ActiveLoop


def test_rekordbox_hot_loop_reads_back_with_its_length() -> None:
    from apps.shared.rekordbox_db import iter_cues

    class Row:
        ContentID, Kind, InMsec, OutMsec, ActiveLoop, Color, Comment = "1", 2, 1_000, 3_000, False, None, None

    class Db:
        def get_cue(self, ContentID=None):
            return [Row()]

    (cue,) = iter_cues(Db(), "1")
    assert (cue.kind, cue.index, cue.loop_length_msec) == ("hot", 1, 2_000)
