"""B2BSLO-05: the continuity route stores what the page posts and answers it back, scored.

[if] a posted batch is not read back with monotonic seq, the page id and an engine receipt stamp [then] fail
[if] since_seq does not page the window (0 = from the oldest kept, N = after N) [then] fail
[if] an unknown sample kind or a negative dropped count is accepted [then] fail (negative control: 422)
[if] the ring evicts rows and the read does not say how many it missed [then] fail
[if] since_seq is past seq_head (engine restarted) [then] the read is refused 409, never an empty window
[if] the summary invents a phase percentile with no FOLLOWING phase samples [then] fail
[if] link.tempo_sync is off [then] both routes answer 403
[if] a retried batch whose first POST was stored is stored again [then] fail (control: a new batch id is stored)
[if] a warn-severity gap counts in the summary [then] fail
- [if] the continuity route loses, invents or silently skips samples [then] fail, [else stop]
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.routes import link_continuity as continuity_routes

pytestmark = pytest.mark.requirement("B2BSLO-05")

POST = "/api/v1/link/continuity/samples"
GET = "/api/v1/link/continuity"


class _Flags:
    def __init__(self, on: bool) -> None:
        self.on = on

    def enabled(self, flag_id: str) -> bool:
        assert flag_id == "link.tempo_sync"
        return self.on


def _client(flag_on: bool = True, capacity: int | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(continuity_routes.router, prefix="/api/v1")
    app.state.feature_flags = _Flags(flag_on)
    if capacity is not None:
        app.state.link_continuity_ring = continuity_routes.ContinuityRing(capacity)
    return TestClient(app)


def _phase(t: int, error_ms: float, role: str = "following") -> dict[str, Any]:
    return {
        "kind": "phase",
        "t_link_us": t,
        "session_beat": t / 500_000,
        "role": role,
        "lock_state": "locked",
        "deck": 1,
        "bpm": 120.0,
        "error_ms": error_ms,
    }


def _gap(perf_kind: str = "xrun") -> dict[str, Any]:
    return {
        "kind": "gap",
        "t_link_us": None,
        "session_beat": None,
        "perf_kind": perf_kind,
        "severity": "error",
        "message": "3 xrun(s) in 2000ms",
    }


def _post(
    client: TestClient,
    samples: list[dict[str, Any]],
    dropped: int = 0,
    page_id: str = "page-a",
    batch_id: str | None = None,
) -> Any:
    body = {"page_id": page_id, "batch_id": batch_id or f"batch-{uuid.uuid4()}", "dropped": dropped, "samples": samples}
    return client.post(POST, json=body)


def test_posted_samples_come_back_stamped_in_seq_order() -> None:
    client = _client()
    first = _post(client, [_phase(1_000_000, 1.0), _phase(1_250_000, -3.0)], dropped=2)
    assert first.status_code == 202, first.text
    assert first.json() == {"accepted": 2, "seq_head": 2, "replayed": False}
    assert _post(client, [_gap()], page_id="page-b").json() == {"accepted": 1, "seq_head": 3, "replayed": False}
    body = client.get(GET, params={"since_seq": 0, "limit": 100}).json()
    assert [row["seq"] for row in body["samples"]] == [1, 2, 3]
    assert [row["page_id"] for row in body["samples"]] == ["page-a", "page-a", "page-b"]
    assert all(isinstance(row["received_link_us"], int) and row["received_link_us"] > 0 for row in body["samples"])
    assert body["samples"][1]["error_ms"] == -3.0 and body["samples"][2]["perf_kind"] == "xrun"
    assert body["dropped_by_pages"] == {"page-a": 2}, "a page with no drops is not retained"
    assert body["counts"] == {"phase": 2, "gap": 1}
    assert (body["seq_head"], body["oldest_seq"], body["evicted"], body["missed"]) == (3, 1, 0, 0)
    summary = body["summary"]
    assert summary["phase_error_following_ms"]["n"] == 2 and summary["phase_error_following_ms"]["p95"] == 3.0
    assert summary["gaps_by_perf_kind"]["xrun"] == 1 and summary["gaps"] == 1
    assert summary["phase_error_p95_ok"] is True


def test_since_seq_pages_the_window() -> None:
    client = _client()
    _post(client, [_phase(1_000_000 + i, float(i)) for i in range(5)])
    page = client.get(GET, params={"since_seq": 2, "limit": 2}).json()
    assert [row["seq"] for row in page["samples"]] == [3, 4] and page["next_since_seq"] == 4
    rest = client.get(GET, params={"since_seq": page["next_since_seq"], "limit": 100}).json()
    assert [row["seq"] for row in rest["samples"]] == [5]
    empty = client.get(GET, params={"since_seq": 5, "limit": 100}).json()
    assert empty["samples"] == [] and empty["next_since_seq"] == 5
    # Control: the summary of an empty window is null, never a made-up zero.
    assert empty["summary"]["phase_error_following_ms"] == {"n": 0, "p50": None, "p95": None, "p99": None, "max": None}
    assert empty["summary"]["phase_error_p95_ok"] is None


def test_on_air_phase_samples_are_not_scored_as_following() -> None:
    client = _client()
    _post(client, [_phase(1_000_000, 40.0, role="on_air")])
    summary = client.get(GET, params={"since_seq": 0, "limit": 10}).json()["summary"]
    assert summary["phase_error_following_ms"]["n"] == 0 and summary["phase_error_following_ms"]["p95"] is None


def test_an_invalid_batch_is_refused_422() -> None:
    client = _client()
    bad_kind = {"kind": "vibes", "t_link_us": 1, "session_beat": None}
    assert _post(client, [bad_kind]).status_code == 422
    assert _post(client, [_phase(1, 0.0)], dropped=-1).status_code == 422
    no_batch_id = client.post(POST, json={"page_id": "page-a", "dropped": 0, "samples": []})
    assert no_batch_id.status_code == 422, "a batch without an id could never be recognized as a replay"
    no_dropped = client.post(POST, json={"page_id": "page-a", "batch_id": "b-1", "samples": []})
    assert no_dropped.status_code == 422, "dropped is required: a page must say what it lost"
    unstamped_phase = {**_phase(1, 0.0), "t_link_us": None}
    assert _post(client, [unstamped_phase]).status_code == 422
    # Nothing from the refused batches was stored.
    assert client.get(GET, params={"since_seq": 0, "limit": 10}).json()["seq_head"] == 0


def test_eviction_is_counted_as_missed() -> None:
    client = _client(capacity=3)
    _post(client, [_phase(1_000_000 + i, 0.5) for i in range(5)])
    body = client.get(GET, params={"since_seq": 0, "limit": 10}).json()
    assert [row["seq"] for row in body["samples"]] == [3, 4, 5]
    assert (body["oldest_seq"], body["evicted"], body["missed"]) == (3, 2, 2)
    caught_up = client.get(GET, params={"since_seq": 3, "limit": 10}).json()
    assert caught_up["missed"] == 0 and [row["seq"] for row in caught_up["samples"]] == [4, 5]


def test_since_seq_past_head_is_refused_409() -> None:
    client = _client()
    _post(client, [_phase(1, 0.0)])
    answer = client.get(GET, params={"since_seq": 7, "limit": 10})
    assert answer.status_code == 409
    assert answer.json()["detail"]["code"] == "since_seq_ahead"


def test_since_seq_and_limit_are_required() -> None:
    client = _client()
    assert client.get(GET, params={"limit": 10}).status_code == 422
    assert client.get(GET, params={"since_seq": 0}).status_code == 422
    assert client.get(GET, params={"since_seq": 0, "limit": 0}).status_code == 422


def test_flag_off_refuses_both_routes() -> None:
    client = _client(flag_on=False)
    assert _post(client, [_phase(1, 0.0)]).status_code == 403
    assert client.get(GET, params={"since_seq": 0, "limit": 10}).status_code == 403


def test_a_replayed_batch_is_stored_once_and_answers_the_first_count() -> None:
    client = _client()
    samples = [_phase(1_000_000, 1.0), _phase(1_250_000, 2.0)]
    first = _post(client, samples, dropped=3, batch_id="batch-1")
    assert first.json() == {"accepted": 2, "seq_head": 2, "replayed": False}
    # The page never saw that answer (lost response) and retries the SAME batch.
    again = _post(client, samples, dropped=3, batch_id="batch-1")
    assert again.status_code == 202, again.text
    assert again.json() == {"accepted": 2, "seq_head": 2, "replayed": True}
    body = client.get(GET, params={"since_seq": 0, "limit": 100}).json()
    assert [row["seq"] for row in body["samples"]] == [1, 2], "a replay must not add duplicate samples"
    assert body["dropped_by_pages"] == {"page-a": 3}, "a replay must not double-count the page's drops"
    # Controls: the same batch id from ANOTHER page, and a new id from this page, are new batches.
    assert _post(client, samples, page_id="page-b", batch_id="batch-1").json()["replayed"] is False
    assert _post(client, samples, batch_id="batch-2").json() == {"accepted": 2, "seq_head": 6, "replayed": False}


def test_a_warn_severity_gap_is_not_an_audible_gap() -> None:
    client = _client()
    warn = {**_gap(), "severity": "warn"}
    _post(client, [warn, _gap()])
    summary = client.get(GET, params={"since_seq": 0, "limit": 100}).json()["summary"]
    assert summary["gaps"] == 1 and summary["gaps_by_perf_kind"]["xrun"] == 1, summary
