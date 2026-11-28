"""Ignore superseded lane responses when aggregating a try-er fanout attempt.

Parallel calibration lanes can finish out of order. A newer attempt must not let a
slower response from an older attempt change completion state, mirroring the
cancelled-flag guard on ``TryerLanes.svelte`` fetch (issue #9328,
``private-path-redacted``). Issue #13035.

Requirements (mini-PRD):
- [if] a response matches the active attempt identity [then] it is recorded toward
  completion, [else stop]
- [if] a response belongs to a superseded attempt [then] completion state is unchanged,
  [else stop]
- [if] all current lane responses arrive [then] the attempt is complete, [else stop]

Acceptance tests (tests/scripts/test_ci_tryer.py):
- [if] a response matches the active attempt identity [then ⛔️]
- [if] a response belongs to a superseded attempt [then ⛔️]
- [if] all current lane responses arrive [then ⛔️]
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Generic, TypeVar

T = TypeVar("T")

__all__ = [
    "AttemptIdentity",
    "LaneResponse",
    "TryerAttemptState",
    "TryerCompletion",
]


@dataclass(frozen=True)
class AttemptIdentity:
    attempt_id: str


@dataclass(frozen=True)
class LaneResponse(Generic[T]):
    attempt_id: str
    lane: str
    body: T | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        if (self.body is None) == (self.error is None):
            raise ValueError("exactly one of body or error must be set on a LaneResponse")


@dataclass(frozen=True)
class TryerCompletion(Generic[T]):
    attempt_id: str
    lanes: Mapping[str, T]


class TryerAttemptState(Generic[T]):
    """Collects at most one response per lane for the current attempt only."""

    def __init__(self, lanes: Sequence[str]) -> None:
        if not lanes:
            raise ValueError("lanes must name at least one lane")
        self._expected = frozenset(lanes)
        self._attempt: AttemptIdentity | None = None
        self._bodies: dict[str, T] = {}
        self._errors: dict[str, str] = {}
        self._complete: TryerCompletion[T] | None = None
        self._failure: str | None = None

    @property
    def attempt(self) -> AttemptIdentity | None:
        return self._attempt

    @property
    def complete(self) -> bool:
        return self._complete is not None

    @property
    def failure(self) -> str | None:
        return self._failure

    @property
    def result(self) -> TryerCompletion[T] | None:
        return self._complete

    def begin_attempt(self, attempt_id: str) -> AttemptIdentity:
        """Start a new attempt, superseding any in-flight partial collection."""
        self._attempt = AttemptIdentity(attempt_id)
        self._bodies.clear()
        self._errors.clear()
        self._complete = None
        self._failure = None
        return self._attempt

    def deliver(self, response: LaneResponse[T]) -> bool:
        """Apply a lane response when it matches the active attempt.

        Returns whether the response changed state. Superseded or unknown-lane
        responses are dropped without touching completion.
        """
        if self._attempt is None:
            return False
        if response.attempt_id != self._attempt.attempt_id:
            return False
        if response.lane not in self._expected:
            return False
        if response.lane in self._bodies or response.lane in self._errors:
            return False
        if response.error is not None:
            self._errors[response.lane] = response.error
            if self._failure is None:
                self._failure = response.error
        else:
            assert response.body is not None
            self._bodies[response.lane] = response.body
        self._maybe_complete()
        return True

    def _maybe_complete(self) -> None:
        if self._attempt is None:
            return
        received = frozenset(self._bodies) | frozenset(self._errors)
        if received != self._expected:
            return
        if self._errors:
            self._complete = None
            return
        self._complete = TryerCompletion(self._attempt.attempt_id, dict(self._bodies))
