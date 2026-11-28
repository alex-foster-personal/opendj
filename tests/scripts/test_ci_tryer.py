"""Superseded try-er lane responses must not change completion (issue #13035).

[if] stale lane completions flip state [then] fanout calibration races lie, [else stop].
"""

from __future__ import annotations

import pytest

from scripts.ci_tryer import LaneResponse, TryerAttemptState

pytestmark = pytest.mark.requirement("TESTINFRA-14742")

LANES = ("blend", "crossfade")


def test_active_lane_response_is_recorded() -> None:
    """[if] a response matches the active attempt identity [then] it is recorded, [else stop]."""
    state = TryerAttemptState(LANES)
    state.begin_attempt("job-b")
    assert state.deliver(LaneResponse("job-b", "blend", body={"lane": "blend"}))
    assert not state.complete
    assert state.result is None
    assert state.failure is None


def test_superseded_attempt_response_is_ignored() -> None:
    """[if] a response belongs to a superseded attempt [then] state is unchanged, [else stop]."""
    state = TryerAttemptState(LANES)
    state.begin_attempt("job-a")
    state.begin_attempt("job-b")
    assert not state.deliver(LaneResponse("job-a", "blend", body={"lane": "stale"}))
    assert state.failure is None
    assert state.result is None


def test_all_current_lane_responses_complete() -> None:
    """[if] all current lane responses arrive [then] completion is reported, [else stop]."""
    state = TryerAttemptState(LANES)
    state.begin_attempt("job-b")
    state.deliver(LaneResponse("job-b", "blend", body={"id": "b-blend"}))
    state.deliver(LaneResponse("job-b", "crossfade", body={"id": "b-xfade"}))
    assert state.complete
    assert state.result is not None
    assert state.result.attempt_id == "job-b"
    assert state.result.lanes == {"blend": {"id": "b-blend"}, "crossfade": {"id": "b-xfade"}}


def test_late_superseded_success_does_not_overwrite_completion() -> None:
    """[if] A resolves after B completed [then] B's lanes stay, [else stop]."""
    state = TryerAttemptState(LANES)
    state.begin_attempt("job-a")
    state.begin_attempt("job-b")
    state.deliver(LaneResponse("job-b", "blend", body={"id": "b1"}))
    state.deliver(LaneResponse("job-b", "crossfade", body={"id": "b2"}))
    state.deliver(LaneResponse("job-a", "blend", body={"id": "a1"}))
    assert state.result is not None
    assert state.result.lanes["blend"]["id"] == "b1"


def test_superseded_failure_does_not_set_failure_while_next_attempt_loads() -> None:
    """[if] a superseded lane fails [then] failure stays unset for the new attempt, [else stop]."""
    state = TryerAttemptState(LANES)
    state.begin_attempt("job-a")
    state.begin_attempt("job-b")
    assert not state.deliver(LaneResponse("job-a", "blend", error="lanes boom"))
    assert state.failure is None
    assert state.complete is False
