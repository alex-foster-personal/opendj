"""Hot cue <-> memory cue convert (CUES-16920): rekordbox cue list parity for moving a cue between kinds.

[if] a hot cue is converted to a memory cue or back [then] it moves under If-Match keeping every field, [else stop].

Regression one-liners:
  - if to-memory without If-Match does not answer 428 then broken
  - if to-memory with a stale revision does not answer 409 with the slot ETag and no write then broken
  - if to-memory on a point hot cue does not store kind memory, and on a loop hot cue kind loop, then broken
  - if the slot is not empty after to-memory then broken
  - if a round trip hot -> memory -> hot changes in_ms, out_ms, comment or color_table_index then broken
  - if the to-memory reversal token does not restore the slot and drop the memory copy then broken
  - if to-hot-cue into an empty slot does not fill it and remove the memory cue then broken
  - if to-hot-cue into an occupied slot is not 409 HOT_CUE_SLOT_OCCUPIED without replace then broken
  - if to-hot-cue with replace true does not overwrite the slot then broken
  - if to-hot-cue on an unknown in_ms is not 404 MEMORY_CUE_NOT_FOUND then broken
  - if to-memory on an empty slot is not 404 HOT_CUE_SLOT_EMPTY then broken
  - if to-memory next to an existing memory cue is not 409 MEMORY_CUE_EXISTS then broken
  - if a convert moves another slot's revision then broken
  - if flagging the converted loop active makes the to-memory undo leave a duplicate loop then broken
  - if the to-hot-cue undo lands a second memory cue on a newer one instead of 409 MEMORY_CUE_EXISTS then broken
  - if the to-hot-cue undo leaves two active loops then broken
"""

# ruff: noqa: F811  # pytest fixtures imported from test_own_cue_store
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.shared.state import cue_store
from tests.webui.test_own_cue_store import (  # noqa: F401  # fixtures
    LOCAL,
    _import,
    _slots,
    _stored,
    client,
    paths,
)

pytestmark = [pytest.mark.requirement("CUES-16920")]

HOT_LOOP = {
    "kind": "hot_cue",
    "slot": "A",
    "in_ms": 12_345,
    "out_ms": 14_567,
    "comment": "drop loop",
    "color_table_index": 5,
    "beat_loop_size": 4,
}
HOT_POINT = {"kind": "hot_cue", "slot": "B", "in_ms": 20_000, "comment": "vocal", "color_table_index": 2}
MEMORY_POINT = {"kind": "memory", "in_ms": 9000, "comment": "intro", "color_table_index": 7}
MEMORY_LOOP = {"kind": "loop", "in_ms": 1000, "out_ms": 3000}
KEPT = ("in_ms", "out_ms", "comment", "color_table_index", "beat_loop_size")


def _seed(state: Path) -> None:
    assert _import(state, LOCAL, [HOT_LOOP, HOT_POINT, MEMORY_POINT, MEMORY_LOOP]) is True


def _memory(client: TestClient) -> dict[str, Any]:
    response = client.get(f"/api/v1/tracks/{LOCAL}/memory-cues")
    assert response.status_code == 200, response.text
    return response.json()


def _to_memory(client: TestClient, slot: str, revision: str | None = None):
    rev = _slots(client, LOCAL)[slot]["revision"] if revision is None else revision
    headers = {"If-Match": rev} if rev else {}
    return client.post(f"/api/v1/tracks/{LOCAL}/hot-cues/{slot}/to-memory", headers=headers)


def _to_hot_cue(client: TestClient, in_ms: int, body: dict[str, Any], revision: str | None = None):
    rev = _memory(client)["revision"] if revision is None else revision
    headers = {"If-Match": rev} if rev else {}
    return client.post(f"/api/v1/tracks/{LOCAL}/memory-cues/{in_ms}/to-hot-cue", json=body, headers=headers)


def _memory_at(client: TestClient, in_ms: int) -> list[dict[str, Any]]:
    return [c for c in _memory(client)["cues"] if c["in_ms"] == in_ms]


def _stored_cue(state: Path, kind: str, in_ms: int) -> dict[str, Any]:
    blob, _source = _stored(state, LOCAL)
    found = [c for c in blob["cues"] if c["kind"] == kind and c["in_ms"] == in_ms]
    assert len(found) == 1, found
    return found[0]


def test_to_memory_without_if_match_is_428_and_stale_is_409(client: TestClient, paths) -> None:
    """[if] to-memory lacks or misstates If-Match [then] 428 or 409 with the slot ETag and no write, [else stop]."""
    _seed(paths.state)
    assert _to_memory(client, "A", revision="").status_code == 428
    before = _stored(paths.state, LOCAL)[0]
    response = _to_memory(client, "A", revision="stale")
    assert response.status_code == 409
    assert response.headers["ETag"] == _slots(client, LOCAL)["A"]["revision"]
    assert _stored(paths.state, LOCAL)[0] == before


def test_to_memory_gives_memory_for_a_point_and_loop_for_a_loop_and_empties_the_slot(client: TestClient, paths) -> None:
    """[if] a point and a loop hot cue go to memory [then] kinds memory and loop, slots empty, [else stop]."""
    _seed(paths.state)
    point = _to_memory(client, "B")
    assert point.status_code == 200, point.text
    assert point.json()["cue"]["kind"] == "memory"
    assert point.headers["ETag"] == point.json()["revision"] == _slots(client, LOCAL)["B"]["revision"]
    assert point.json()["memory_revision"] == _memory(client)["revision"]
    loop = _to_memory(client, "A")
    assert loop.status_code == 200, loop.text
    assert loop.json()["cue"]["kind"] == "loop"
    slots = _slots(client, LOCAL)
    assert slots["A"]["cue"] is None and slots["B"]["cue"] is None
    assert [c["kind"] for c in _memory_at(client, 12_345)] == ["loop"]
    assert [c["kind"] for c in _memory_at(client, 20_000)] == ["memory"]


def test_round_trip_keeps_every_field_byte_for_byte(client: TestClient, paths) -> None:
    """[if] hot A goes to memory and back to A [then] position, loop end, comment, colour are unchanged, [else stop]."""
    _seed(paths.state)
    original = _stored_cue(paths.state, "hot_cue", 12_345)
    assert _to_memory(client, "A").status_code == 200
    as_memory = _stored_cue(paths.state, "loop", 12_345)
    assert {k: as_memory[k] for k in KEPT} == {k: original[k] for k in KEPT}
    back = _to_hot_cue(client, 12_345, {"slot": "A"})
    assert back.status_code == 200, back.text
    again = _stored_cue(paths.state, "hot_cue", 12_345)
    assert again == original
    wire = _slots(client, LOCAL)["A"]["cue"]
    assert (wire["in_ms"], wire["out_ms"], wire["comment"], wire["color_table_index"]) == (
        12_345,
        14_567,
        "drop loop",
        5,
    )


def test_to_memory_reversal_restores_the_slot_without_a_duplicate(client: TestClient, paths) -> None:
    """[if] the to-memory reversal token is restored [then] slot A is back and the memory copy is gone, [else stop]."""
    _seed(paths.state)
    original = _slots(client, LOCAL)["A"]["cue"]
    converted = _to_memory(client, "A").json()
    restored = client.put(
        f"/api/v1/tracks/{LOCAL}/hot-cues/A/restore",
        json={"reversal_id": converted["reversal"]["reversal_id"]},
        headers={"If-Match": converted["revision"]},
    )
    assert restored.status_code == 200, restored.text
    cue = _slots(client, LOCAL)["A"]["cue"]
    assert {k: cue[k] for k in KEPT} == {k: original[k] for k in KEPT}
    assert _memory_at(client, 12_345) == []


def test_to_hot_cue_reversal_puts_the_memory_cue_back(client: TestClient, paths) -> None:
    """[if] the to-hot-cue reversal token is restored [then] the slot empties and the memory cue returns, [else stop]."""
    _seed(paths.state)
    before = _memory(client)["cues"]
    converted = _to_hot_cue(client, 9000, {"slot": "C"}).json()
    restored = client.put(
        f"/api/v1/tracks/{LOCAL}/hot-cues/C/restore",
        json={"reversal_id": converted["reversal"]["reversal_id"]},
        headers={"If-Match": converted["revision"]},
    )
    assert restored.status_code == 200, restored.text
    assert _slots(client, LOCAL)["C"]["cue"] is None
    assert _memory(client)["cues"] == before


def _restore(client: TestClient, slot: str, converted: dict[str, Any]):
    return client.put(
        f"/api/v1/tracks/{LOCAL}/hot-cues/{slot}/restore",
        json={"reversal_id": converted["reversal"]["reversal_id"]},
        headers={"If-Match": converted["revision"]},
    )


def _set_active(client: TestClient, in_ms: int) -> None:
    response = client.put(
        f"/api/v1/tracks/{LOCAL}/memory-cues/{in_ms}/active",
        json={"active": True},
        headers={"If-Match": _memory(client)["revision"]},
    )
    assert response.status_code == 200, response.text


def test_to_memory_reversal_takes_out_a_loop_flagged_active_since(client: TestClient, paths) -> None:
    """[if] the converted loop was flagged active before the undo [then] its memory copy still goes, [else stop]."""
    _seed(paths.state)
    converted = _to_memory(client, "A").json()
    _set_active(client, 12_345)
    assert _restore(client, "A", converted).status_code == 200
    assert _memory_at(client, 12_345) == []


def test_to_hot_cue_reversal_refuses_to_double_a_newer_memory_cue(client: TestClient, paths) -> None:
    """[if] a new memory cue took the spot before the undo [then] 409 MEMORY_CUE_EXISTS, no write, [else stop]."""
    _seed(paths.state)
    converted = _to_hot_cue(client, 9000, {"slot": "C"}).json()
    rev = _memory(client)["revision"]
    added = client.post(f"/api/v1/tracks/{LOCAL}/memory-cues", json={"in_ms": 9000}, headers={"If-Match": rev})
    assert added.status_code == 200, added.text
    before = _stored(paths.state, LOCAL)[0]
    refused = _restore(client, "C", converted)
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "MEMORY_CUE_EXISTS"
    assert refused.headers["ETag"] == converted["revision"]
    assert _stored(paths.state, LOCAL)[0] == before


def test_to_hot_cue_reversal_keeps_one_active_loop(client: TestClient, paths) -> None:
    """[if] another loop went active before the undo [then] the restored loop comes back inactive, [else stop]."""
    _seed(paths.state)
    _set_active(client, 1000)
    converted = _to_hot_cue(client, 1000, {"slot": "C"}).json()
    rev = _memory(client)["revision"]
    added = client.post(
        f"/api/v1/tracks/{LOCAL}/memory-cues", json={"in_ms": 5000, "out_ms": 6000}, headers={"If-Match": rev}
    )
    assert added.status_code == 200, added.text
    _set_active(client, 5000)
    assert _restore(client, "C", converted).status_code == 200
    assert [c["in_ms"] for c in _memory(client)["cues"] if c["active_loop"]] == [5000]
    assert _memory_at(client, 1000) != []


def test_to_hot_cue_fills_an_empty_slot_and_removes_the_memory_cue(client: TestClient, paths) -> None:
    """[if] a memory cue goes to an empty slot [then] the slot holds it and memory-cues no longer does, [else stop]."""
    _seed(paths.state)
    response = _to_hot_cue(client, 9000, {"slot": "C"})
    assert response.status_code == 200, response.text
    assert response.headers["ETag"] == response.json()["memory_revision"] == _memory(client)["revision"]
    cue = _slots(client, LOCAL)["C"]["cue"]
    assert (cue["in_ms"], cue["comment"], cue["color_table_index"]) == (9000, "intro", 7)
    assert _memory_at(client, 9000) == []


def test_to_hot_cue_refuses_an_occupied_slot_unless_replace(client: TestClient, paths) -> None:
    """[if] the slot is taken [then] 409 HOT_CUE_SLOT_OCCUPIED with no write, unless replace: true, [else stop]."""
    _seed(paths.state)
    before = _stored(paths.state, LOCAL)[0]
    refused = _to_hot_cue(client, 9000, {"slot": "B"})
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "HOT_CUE_SLOT_OCCUPIED"
    assert _stored(paths.state, LOCAL)[0] == before
    replaced = _to_hot_cue(client, 9000, {"slot": "B", "replace": True})
    assert replaced.status_code == 200, replaced.text
    assert _slots(client, LOCAL)["B"]["cue"]["in_ms"] == 9000


def test_missing_sources_are_404(client: TestClient, paths) -> None:
    """[if] to-hot-cue names no memory cue or to-memory an empty slot [then] each is 404 with its code, [else stop]."""
    _seed(paths.state)
    missing = _to_hot_cue(client, 4242, {"slot": "C"})
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "MEMORY_CUE_NOT_FOUND"
    empty = _to_memory(client, "D")
    assert empty.status_code == 404
    assert empty.json()["detail"]["code"] == "HOT_CUE_SLOT_EMPTY"
    assert _to_hot_cue(client, 9000, {"slot": "C", "extra": 1}).status_code == 422


def test_to_memory_next_to_a_memory_cue_is_refused(client: TestClient, paths) -> None:
    """[if] a memory cue starts within 10 ms of the hot cue [then] 409 MEMORY_CUE_EXISTS and no write, [else stop]."""
    _seed(paths.state)
    assert _to_hot_cue(client, 9000, {"slot": "C"}).status_code == 200
    rev = _memory(client)["revision"]
    added = client.post(f"/api/v1/tracks/{LOCAL}/memory-cues", json={"in_ms": 9005}, headers={"If-Match": rev})
    assert added.status_code == 200, added.text
    before = _stored(paths.state, LOCAL)[0]
    response = _to_memory(client, "C")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "MEMORY_CUE_EXISTS"
    assert _stored(paths.state, LOCAL)[0] == before


def test_a_convert_leaves_other_slots_alone(client: TestClient, paths) -> None:
    """[if] slot A is converted [then] no other slot revision moves, [else stop]."""
    _seed(paths.state)
    before = {s: row["revision"] for s, row in _slots(client, LOCAL).items() if s != "A"}
    assert _to_memory(client, "A").status_code == 200
    assert _to_hot_cue(client, 12_345, {"slot": "A"}).status_code == 200
    assert {s: row["revision"] for s, row in _slots(client, LOCAL).items() if s != "A"} == before


def test_store_round_trip_without_http() -> None:
    """[if] the store converts hot -> memory -> hot directly [then] the stored cue is unchanged, [else stop]."""
    original = cue_store.normalize_cue(HOT_LOOP)
    state = cue_store.StoredCues(stable_id=LOCAL, cues=[original], generations={}, reversals={}, source=None)
    written: list[dict[str, Any]] = []
    out = cue_store.hot_cue_to_memory(
        state, "A", expected_revision=cue_store.hot_cue_slots(state)[0]["revision"], write=written.append
    )
    as_memory = cue_store.StoredCues(
        stable_id=LOCAL,
        cues=[cue_store.normalize_cue(c) for c in written[-1]["cues"]],
        generations=written[-1]["generations"],
        reversals=written[-1]["reversals"],
        source="webui",
    )
    assert out["cue"]["kind"] == "loop"
    cue_store.memory_cue_to_hot_cue(
        as_memory,
        12_345,
        "A",
        replace_existing=False,
        expected_revision=out["memory_revision"],
        write=written.append,
    )
    assert written[-1]["cues"] == [original]
