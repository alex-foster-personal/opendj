"""Memory cue MEMORY and DELETE (CUES-15649): rekordbox parity for storing a memory cue at the playhead.

[if] a memory cue is added or deleted [then] it is stored or removed under If-Match, a near-duplicate refused, [else stop].

Regression one-liners:
  - if POST without If-Match does not answer 428 then broken
  - if POST with a stale revision does not answer 409 with the current ETag and no write then broken
  - if POST {in_ms} does not store a point memory cue and move the revision then broken
  - if POST {in_ms, out_ms} does not store a memory loop then broken
  - if a second POST within 10 ms of a memory cue is not 409 MEMORY_CUE_EXISTS then broken
  - if DELETE does not remove exactly the cue at in_ms then broken
  - if DELETE on an in_ms with no memory cue does not answer 404 then broken
  - if a memory cue write changes a hot-cue slot revision then broken
"""

# ruff: noqa: F811  # pytest fixtures imported from test_own_cue_store
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.webui.test_own_cue_store import (  # noqa: F401  # fixtures
    LOCAL,
    _import,
    _slots,
    _stored,
    client,
    paths,
)

pytestmark = [pytest.mark.requirement("CUES-15649")]

LOOP = {"kind": "loop", "in_ms": 1000, "out_ms": 3000}
POINT = {"kind": "memory", "in_ms": 9000}
HOT = {"kind": "hot_cue", "slot": "A", "in_ms": 11_000}


def _seed(state: Path) -> None:
    assert _import(state, LOCAL, [LOOP, POINT, HOT]) is True


def _memory(client: TestClient) -> dict[str, Any]:
    response = client.get(f"/api/v1/tracks/{LOCAL}/memory-cues")
    assert response.status_code == 200, response.text
    return response.json()


def _add(client: TestClient, body: dict[str, Any], revision: str | None = None):
    rev = _memory(client)["revision"] if revision is None else revision
    headers = {"If-Match": rev} if rev else {}
    return client.post(f"/api/v1/tracks/{LOCAL}/memory-cues", json=body, headers=headers)


def _delete(client: TestClient, in_ms: int, revision: str | None = None):
    rev = _memory(client)["revision"] if revision is None else revision
    headers = {"If-Match": rev} if rev else {}
    return client.delete(f"/api/v1/tracks/{LOCAL}/memory-cues/{in_ms}", headers=headers)


def _positions(client: TestClient) -> list[tuple[str, int, int | None]]:
    return [(c["kind"], c["in_ms"], c["out_ms"]) for c in _memory(client)["cues"]]


def test_post_without_if_match_is_428(client: TestClient, paths) -> None:
    """[if] POST has no If-Match [then] it answers 428, [else stop]."""
    _seed(paths.state)
    assert _add(client, {"in_ms": 5000}, revision="").status_code == 428


def test_stale_revision_is_409_with_current_etag_and_no_write(client: TestClient, paths) -> None:
    """[if] POST carries a stale revision [then] it answers 409 with the current ETag, no write, [else stop]."""
    _seed(paths.state)
    before = _positions(client)
    response = _add(client, {"in_ms": 5000}, revision="stale")
    assert response.status_code == 409
    assert response.headers["ETag"] == _memory(client)["revision"]
    assert _positions(client) == before


def test_post_stores_a_point_memory_cue_and_moves_the_revision(client: TestClient, paths) -> None:
    """[if] POST {in_ms} succeeds [then] a point memory cue is stored and the revision moves, [else stop]."""
    _seed(paths.state)
    old = _memory(client)["revision"]
    response = _add(client, {"in_ms": 5000})
    assert response.status_code == 200, response.text
    assert response.headers["ETag"] == response.json()["revision"] != old
    assert ("memory", 5000, None) in _positions(client)
    assert _stored(paths.state, LOCAL)[1] == "webui"


def test_post_with_out_ms_stores_a_memory_loop(client: TestClient, paths) -> None:
    """[if] POST {in_ms, out_ms} succeeds [then] a memory loop over that span is stored, [else stop]."""
    _seed(paths.state)
    assert _add(client, {"in_ms": 20_000, "out_ms": 24_000}).status_code == 200
    assert ("loop", 20_000, 24_000) in _positions(client)
    assert _add(client, {"in_ms": 30_000, "out_ms": 29_000}).status_code == 422


def test_a_second_add_within_10_ms_is_refused(client: TestClient, paths) -> None:
    """[if] a memory cue starts within 10 ms [then] POST answers 409 MEMORY_CUE_EXISTS, [else stop]."""
    _seed(paths.state)
    before = _positions(client)
    for in_ms in (9000, 9010, 8990, 1005):
        response = _add(client, {"in_ms": in_ms})
        assert response.status_code == 409, in_ms
        assert response.json()["detail"]["code"] == "MEMORY_CUE_EXISTS"
    assert _positions(client) == before
    assert _add(client, {"in_ms": 9011}).status_code == 200


def test_delete_removes_exactly_the_cue_at_in_ms(client: TestClient, paths) -> None:
    """[if] DELETE names a memory cue or loop [then] only that one is removed, [else stop]."""
    _seed(paths.state)
    assert _delete(client, 9000).status_code == 200
    assert _positions(client) == [("loop", 1000, 3000)]
    assert _delete(client, 1000).status_code == 200
    assert _positions(client) == []


def test_delete_without_a_memory_cue_is_404_and_needs_if_match(client: TestClient, paths) -> None:
    """[if] DELETE names no memory cue or lacks If-Match [then] it answers 404 or 428, [else stop]."""
    _seed(paths.state)
    assert _delete(client, 11_000).status_code == 404
    assert _delete(client, 9000, revision="").status_code == 428
    assert _delete(client, 9000, revision="stale").status_code == 409


def test_memory_cue_writes_leave_hot_cue_slot_revisions_alone(client: TestClient, paths) -> None:
    """[if] a memory cue is added or deleted [then] no hot-cue slot revision moves, [else stop]."""
    _seed(paths.state)
    before = {slot: row["revision"] for slot, row in _slots(client, LOCAL).items()}
    assert _add(client, {"in_ms": 5000}).status_code == 200
    assert _delete(client, 5000).status_code == 200
    assert {slot: row["revision"] for slot, row in _slots(client, LOCAL).items()} == before
