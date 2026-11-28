"""Active memory loop per track (CUES-9967): rekordbox / CDJ ACTIVE LOOP parity.

[if] a stored memory loop is flagged active [then] it is the only active loop on the track, under the hot-cue If-Match rule, [else stop].

Regression one-liners:
  - if PUT without If-Match does not answer 428 then broken
  - if PUT with a stale revision does not answer 409 with the current ETag and no write then broken
  - if setting loop 1000 active does not show exactly that loop active then broken
  - if setting loop 5000 active does not clear loop 1000 then broken
  - if PUT on a point memory cue does not answer 409 CUE_NOT_A_MEMORY_LOOP then broken
  - if PUT on an in_ms with no cue does not answer 404 then broken
  - if active false does not clear the flag then broken
  - if the active-loop write changes a hot-cue slot revision then broken
  - if a rekordbox-imported ActiveLoop flag is not served active then broken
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
    _save,
    _slots,
    _stored,
    client,
    paths,
)

pytestmark = [pytest.mark.requirement("CUES-9967")]

LOOP_A = {"kind": "loop", "in_ms": 1000, "out_ms": 3000}
LOOP_B = {"kind": "loop", "in_ms": 5000, "out_ms": 7000}
POINT = {"kind": "memory", "in_ms": 9000}
HOT = {"kind": "hot_cue", "slot": "A", "in_ms": 11_000}


def _seed(state: Path, *extra: dict[str, Any]) -> None:
    assert _import(state, LOCAL, [LOOP_A, LOOP_B, POINT, HOT, *extra]) is True


def _memory(client: TestClient) -> dict[str, Any]:
    response = client.get(f"/api/v1/tracks/{LOCAL}/memory-cues")
    assert response.status_code == 200, response.text
    assert response.headers["ETag"] == response.json()["revision"]
    return response.json()


def _set(client: TestClient, in_ms: int, active: bool, revision: str | None = None):
    rev = _memory(client)["revision"] if revision is None else revision
    headers = {"If-Match": rev} if rev else {}
    return client.put(
        f"/api/v1/tracks/{LOCAL}/memory-cues/{in_ms}/active", json={"active": active}, headers=headers
    )


def _active_in(client: TestClient) -> list[int]:
    return [c["in_ms"] for c in _memory(client)["cues"] if c["active_loop"]]


def test_put_without_if_match_is_428(client: TestClient, paths) -> None:
    _seed(paths.state)
    assert _set(client, 1000, True, revision="").status_code == 428


def test_stale_revision_is_409_with_current_etag_and_no_write(client: TestClient, paths) -> None:
    _seed(paths.state)
    response = _set(client, 1000, True, revision="stale")
    assert response.status_code == 409
    assert response.headers["ETag"] == _memory(client)["revision"]
    assert _active_in(client) == []


def test_setting_a_loop_active_flags_exactly_that_loop(client: TestClient, paths) -> None:
    _seed(paths.state)
    response = _set(client, 1000, True)
    assert response.status_code == 200, response.text
    assert response.json()["active"]["in_ms"] == 1000
    assert response.headers["ETag"] == _memory(client)["revision"]
    assert _active_in(client) == [1000]
    assert _stored(paths.state, LOCAL)[1] == "webui"


def test_a_second_active_loop_clears_the_first(client: TestClient, paths) -> None:
    _seed(paths.state)
    _set(client, 1000, True)
    assert _set(client, 5000, True).status_code == 200
    assert _active_in(client) == [5000]


def test_a_point_memory_cue_is_refused_with_409(client: TestClient, paths) -> None:
    _seed(paths.state)
    response = _set(client, 9000, True)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "CUE_NOT_A_MEMORY_LOOP"


def test_a_hot_cue_position_is_refused_with_409(client: TestClient, paths) -> None:
    _seed(paths.state)
    assert _set(client, 11_000, True).json()["detail"]["code"] == "CUE_NOT_A_MEMORY_LOOP"


def test_an_unknown_position_is_404(client: TestClient, paths) -> None:
    _seed(paths.state)
    assert _set(client, 4242, True).status_code == 404


def test_active_false_clears_the_flag(client: TestClient, paths) -> None:
    _seed(paths.state)
    _set(client, 1000, True)
    response = _set(client, 1000, False)
    assert response.status_code == 200
    assert response.json()["active"] is None
    assert _active_in(client) == []


def test_the_active_loop_write_leaves_hot_cue_revisions_alone(client: TestClient, paths) -> None:
    _seed(paths.state)
    before = {slot: row["revision"] for slot, row in _slots(client, LOCAL).items()}
    _set(client, 1000, True)
    assert {slot: row["revision"] for slot, row in _slots(client, LOCAL).items()} == before
    assert _save(client, LOCAL, "B", 20_000).status_code == 200


def test_a_rekordbox_imported_active_flag_is_kept(client: TestClient, paths) -> None:
    assert _import(paths.state, LOCAL, [{**LOOP_A, "active_loop": True}, LOOP_B]) is True
    memory = _memory(client)
    assert memory["active"]["in_ms"] == 1000
    assert _active_in(client) == [1000]


def test_a_track_with_no_cues_has_no_active_loop(client: TestClient) -> None:
    memory = _memory(client)
    assert memory["cues"] == []
    assert memory["active"] is None
