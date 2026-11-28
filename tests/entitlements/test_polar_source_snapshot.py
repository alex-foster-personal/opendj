"""Snapshot, refresh, and outage behaviour for :class:`PolarEntitlementSource`.

[if] a Polar outage cuts off a subject with a fresh-enough snapshot [then] broken, [else stop].
"""

from __future__ import annotations

import threading
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from apps.entitlements.polar import (
    HONOR_SNAPSHOT_FOR_S,
    REFRESH_AFTER_S,
    PolarEntitlementSource,
    PolarError,
    PolarUnavailable,
)
from tests.entitlements.polar_source_test_support import (
    FEATURE,
    NOW,
    SUBJECT,
    Clock,
    Fetch,
    _config,
    _source,
    _sub,
)

pytestmark = pytest.mark.requirement("CSPAY-01")


def test_a_fresh_snapshot_is_served_without_asking_polar(tmp_path: Path) -> None:
    fetch, clock = Fetch([_sub("active")]), Clock()
    source = _source(tmp_path, fetch, clock)
    assert source.standing(SUBJECT, FEATURE) == source.standing(SUBJECT, FEATURE)
    assert fetch.calls == 1
    clock.now += REFRESH_AFTER_S + 1
    fetch.answer = [_sub("canceled", ended=NOW)]
    found = source.standing(SUBJECT, FEATURE)
    assert fetch.calls == 2 and found is not None and found.state == "read_only"


def test_a_snapshot_dated_in_the_future_is_neither_served_nor_kept(tmp_path: Path) -> None:
    fetch, clock = Fetch([_sub("active")]), Clock()
    source = _source(tmp_path, fetch, clock)
    source.standing(SUBJECT, FEATURE)
    clock.now -= 3600  # the host clock moves back an hour after the row was written
    fetch.answer = [_sub("unpaid", ended=NOW - timedelta(days=1))]
    found = source.standing(SUBJECT, FEATURE)
    assert fetch.calls == 2 and found is not None and found.state == "read_only"
    # The future-dated row was replaced, so the new answer is now served as fresh.
    clock.now += 60
    assert source.standing(SUBJECT, FEATURE) == found and fetch.calls == 2
    # And through an outage, a future-dated row is never honored.
    clock.now -= 3600
    fetch.fail = PolarUnavailable("down")
    with pytest.raises(PolarUnavailable):
        source.standing(SUBJECT, FEATURE)


def test_an_outage_honors_the_snapshot_then_stops(tmp_path: Path) -> None:
    fetch, clock = Fetch([_sub("active")]), Clock()
    source = _source(tmp_path, fetch, clock)
    source.standing(SUBJECT, FEATURE)
    fetch.fail = PolarUnavailable("sandbox down")
    clock.now += HONOR_SNAPSHOT_FOR_S - 60
    found = source.standing(SUBJECT, FEATURE)
    assert found is not None and found.state == "active"
    clock.now += 120
    with pytest.raises(PolarError, match="sandbox down"):
        source.standing(SUBJECT, FEATURE)


def test_a_request_that_times_out_past_the_window_does_not_serve_the_snapshot(tmp_path: Path) -> None:
    fetch, clock = Fetch([_sub("active")]), Clock()
    source = _source(tmp_path, fetch, clock)
    source.standing(SUBJECT, FEATURE)
    clock.now += HONOR_SNAPSHOT_FOR_S - 5  # The request starts inside the window...

    class TimesOut(Fetch):
        def __call__(self, subject: str) -> list[dict[str, Any]]:
            clock.now += 15  # ...and Polar times out after it has closed.
            raise PolarUnavailable("timed out")

    source._fetch = TimesOut([])
    with pytest.raises(PolarError, match="timed out"):
        source.standing(SUBJECT, FEATURE)


def test_an_outage_with_no_snapshot_raises(tmp_path: Path) -> None:
    fetch = Fetch([])
    fetch.fail = PolarUnavailable("down")
    with pytest.raises(PolarError):
        _source(tmp_path, fetch, Clock()).standing(SUBJECT, FEATURE)


def test_an_unreadable_answer_never_replaces_a_good_snapshot(tmp_path: Path) -> None:
    fetch, clock = Fetch([_sub("active")]), Clock()
    source = _source(tmp_path, fetch, clock)
    source.standing(SUBJECT, FEATURE)
    fetch.answer = [_sub("frozen")]
    clock.now += REFRESH_AFTER_S + 1
    with pytest.raises(PolarError, match="frozen"):  # an unknown status raises (CSPAY-01)
        source.standing(SUBJECT, FEATURE)
    fetch.fail = PolarUnavailable("down")  # the good snapshot was not overwritten
    found = source.standing(SUBJECT, FEATURE)
    assert found is not None and found.state == "active"


def test_the_snapshot_survives_a_restart_and_keeps_no_personal_fields(tmp_path: Path) -> None:
    fetch, clock = Fetch([_sub("active", customer={"email": "dj@example.invalid"})]), Clock()
    _source(tmp_path, fetch, clock).standing(SUBJECT, FEATURE)
    reopened = _source(tmp_path, Fetch([]), clock)
    found = reopened.standing(SUBJECT, FEATURE)
    assert found is not None and found.state == "active"
    assert b"dj@example.invalid" not in (tmp_path / "snap.sqlite").read_bytes()


def test_a_slower_older_fetch_never_overwrites_a_newer_one(tmp_path: Path) -> None:
    clock = Clock()
    newer = PolarEntitlementSource(_config(tmp_path), fetch=Fetch([_sub("canceled", ended=NOW)]), clock=clock)

    class Slow(Fetch):
        def __call__(self, subject: str) -> list[dict[str, Any]]:
            clock.now += 1
            newer.reconcile(subject)  # a later request lands while this one is in flight
            return super().__call__(subject)

    older = PolarEntitlementSource(_config(tmp_path), fetch=Slow([_sub("active")]), clock=clock)
    # It answers with the stored winner, never its own superseded rows.
    assert [sub["status"] for sub in older.reconcile(SUBJECT)] == ["canceled"]
    found = PolarEntitlementSource(_config(tmp_path), fetch=Fetch([]), clock=clock).standing(SUBJECT, FEATURE)
    assert found is not None and found.state == "read_only"


def test_reconciles_of_one_subject_never_overlap_at_polar(tmp_path: Path) -> None:
    # Polar's view decides which answer is newer, not the hub's start order, so a second
    # reconcile of the same subject must not reach Polar until the first has stored its answer.
    first_in_flight, release = threading.Event(), threading.Event()
    in_flight, overlapped = [0], [False]
    answers = [[_sub("active")], [_sub("canceled", ended=NOW)]]

    def fetch(subject: str) -> list[dict[str, Any]]:
        in_flight[0] += 1
        overlapped[0] = overlapped[0] or in_flight[0] > 1
        answer = answers.pop(0)
        if answer[0]["status"] == "active":
            first_in_flight.set()
            release.wait(5)
        in_flight[0] -= 1
        return answer

    ticks = iter(range(10**6))
    source = PolarEntitlementSource(_config(tmp_path), fetch=fetch, clock=lambda: Clock().now + next(ticks))
    first = threading.Thread(target=source.reconcile, args=(SUBJECT,))
    first.start()
    assert first_in_flight.wait(5)
    second = threading.Thread(target=source.reconcile, args=(SUBJECT,))
    second.start()
    second.join(0.3)
    release.set()
    first.join(5)
    second.join(5)
    assert not overlapped[0]
    after = Clock()
    after.now += next(ticks)  # read back at a time after both stamps, so the stored row is served
    found = PolarEntitlementSource(_config(tmp_path), fetch=Fetch([]), clock=after).standing(SUBJECT, FEATURE)
    assert found is not None and found.state == "read_only"  # Polar's later answer is the one kept


def test_reads_queued_behind_a_refresh_use_its_answer_not_another_fetch(tmp_path: Path) -> None:
    # A burst of reads just after the snapshot goes stale must cost Polar one call, not one
    # per request: a read that waited on the subject lock serves what the refresh stored.
    clock = Clock()
    in_flight, release = threading.Event(), threading.Event()

    class Blocks(Fetch):
        def __call__(self, subject: str) -> list[dict[str, Any]]:
            if self.calls == 1:  # the second call is the refresh under test
                in_flight.set()
                release.wait(5)
            return super().__call__(subject)

    fetch = Blocks([_sub("active")])
    source = _source(tmp_path, fetch, clock)
    source.reconcile(SUBJECT)
    clock.now += REFRESH_AFTER_S + 1
    first = threading.Thread(target=source.standing, args=(SUBJECT, FEATURE))
    first.start()
    assert in_flight.wait(5)
    second = threading.Thread(target=source.standing, args=(SUBJECT, FEATURE))
    second.start()
    second.join(0.3)
    release.set()
    first.join(5)
    second.join(5)
    assert fetch.calls == 2
    source.reconcile(SUBJECT)  # Control: the billing refresh is still forced to ask Polar.
    assert fetch.calls == 3


def test_a_failed_refresh_falls_back_to_the_newest_stored_answer(tmp_path: Path) -> None:
    clock = Clock()
    seeded = PolarEntitlementSource(_config(tmp_path), fetch=Fetch([_sub("active")]), clock=clock)
    seeded.reconcile(SUBJECT)
    clock.now += REFRESH_AFTER_S + 1
    newer = PolarEntitlementSource(_config(tmp_path), fetch=Fetch([_sub("canceled", ended=NOW)]), clock=clock)

    class FailsAfterANewerWrite(Fetch):
        def __call__(self, subject: str) -> list[dict[str, Any]]:
            newer.reconcile(subject)  # another request stores a newer answer while this one is in flight
            raise PolarUnavailable("polar down")

    failing = PolarEntitlementSource(_config(tmp_path), fetch=FailsAfterANewerWrite([]), clock=clock)
    found = failing.standing(SUBJECT, FEATURE)
    assert found is not None and found.state == "read_only"


def test_a_snapshot_from_another_polar_account_is_never_honored(tmp_path: Path) -> None:
    fetch, clock = Fetch([_sub("active")]), Clock()
    PolarEntitlementSource(_config(tmp_path), fetch=fetch, clock=clock).standing(SUBJECT, FEATURE)
    promoted = Fetch([])
    promoted.fail = PolarUnavailable("production down")
    for override in ({"server": "production"}, {"access_token": "polar_oat_other_org"}):
        source = PolarEntitlementSource(_config(tmp_path, **override), fetch=promoted, clock=clock)
        with pytest.raises(PolarError, match="production down"):
            source.standing(SUBJECT, FEATURE)
    # Control: the same account still honors its own snapshot through the outage.
    fetch.fail = PolarUnavailable("sandbox down")
    found = PolarEntitlementSource(_config(tmp_path), fetch=fetch, clock=clock).standing(SUBJECT, FEATURE)
    assert found is not None and found.state == "active"
