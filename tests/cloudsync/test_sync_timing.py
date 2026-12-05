"""Positive controls for :mod:`apps.sync_hub.sync_timing` wired through ``run_sync``.

``spoke_a`` and ``hub`` come from ``tests/cloudsync/conftest.py`` (re-exported from
``test_hub_sync``); do not redefine them here or they shadow the shared fixtures.
"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from apps.shared.state import db as state_db
from apps.sync_hub import client
from apps.sync_hub.sync_forecast import read_forecast
from apps.sync_hub.sync_timing import PhaseTimer
from tests.cloudsync.test_hub_sync import _seed_common_track, _sync, _TestClientTransport


@pytest.fixture(autouse=True)
def _no_hub_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """``MDT_IS_HUB`` from the developer's shell must not steer these tests."""
    monkeypatch.delenv("MDT_IS_HUB", raising=False)


class _DelayTransport:
    """Wrap a hub transport and sleep on selected calls."""

    __test__ = False

    def __init__(
        self,
        inner: _TestClientTransport,
        *,
        hello_delay_s: float = 0.0,
        digest_delay_s: float = 0.0,
    ) -> None:
        self._inner = inner
        self._hello_delay_s = hello_delay_s
        self._digest_delay_s = digest_delay_s

    def post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        if self._hello_delay_s and path.endswith("/hello"):
            time.sleep(self._hello_delay_s)
        return self._inner.post(path, payload)

    def get(self, path: str, params: Mapping[str, str | Sequence[str]]) -> dict[str, Any]:
        if self._digest_delay_s and path.endswith("/digest"):
            time.sleep(self._digest_delay_s)
        return self._inner.get(path, params)


def test_hello_delay_increases_hello_and_total_timings(spoke_a: Path, hub: _TestClientTransport) -> None:
    transport = _DelayTransport(hub, hello_delay_s=0.2)
    result = client.run_sync(spoke_a, "http://hub.invalid", transport=transport, name="spoke-a")
    assert result.timings is not None
    assert result.timings.hello_s >= 0.2
    assert result.timings.total_s >= result.timings.hello_s


_TRANSACTION_CONTROL = frozenset({"BEGIN", "COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE"})


@pytest.mark.requirement("PERF-CAPTURE-01")
def test_local_digest_delay_increases_local_digest_and_total_timings(spoke_a: Path, hub: _TestClientTransport) -> None:
    """[if] local sync_digest is slowed [then] local_digest_s rises, [else stop]."""
    prior = _sync(spoke_a, hub, "spoke-a")
    delay_s = 0.2
    conn = state_db.open_rw(client.state_db_path(spoke_a))
    slept = False

    def on_statement(sql: str) -> None:
        nonlocal slept
        verb = sql.lstrip().split(None, 1)[0].upper()
        if verb in _TRANSACTION_CONTROL:
            return
        if not conn.in_transaction or slept:
            return
        slept = True
        time.sleep(delay_s)

    try:
        conn.set_trace_callback(on_statement)
        timer = PhaseTimer()
        client._digests(hub, conn, prior.machine_id, timer=timer)
        timings = timer.finish(prior, needs_full_offer_at_start=False)
    finally:
        conn.set_trace_callback(None)
        conn.close()

    assert timings.local_digest_s >= delay_s
    assert timings.total_s >= timings.local_digest_s


def test_digest_delay_increases_digest_timing(spoke_a: Path, hub: _TestClientTransport) -> None:
    _sync(spoke_a, hub, "spoke-a")
    transport = _DelayTransport(hub, digest_delay_s=0.2)
    result = client.run_sync(spoke_a, "http://hub.invalid", transport=transport, name="spoke-a")
    assert result.timings is not None
    assert result.timings.digest_s >= 0.2


def test_first_then_noop_classification(spoke_a: Path, hub: _TestClientTransport) -> None:
    _seed_common_track((spoke_a,), "trk-timing-1")
    first = client.run_sync(spoke_a, "http://hub.invalid", transport=hub, name="spoke-a")
    assert first.timings is not None
    assert first.timings.kind == "first"

    second = client.run_sync(spoke_a, "http://hub.invalid", transport=hub, name="spoke-a")
    assert second.timings is not None
    assert second.timings.kind == "noop"
    assert second.pushed == 0
    assert second.pulled == 0
    assert second.rounds == 1


def test_forecast_is_persisted_before_push_or_library_mutation(
    spoke_a: Path,
    spoke_b: Path,
    hub: _TestClientTransport,
) -> None:
    _seed_common_track((spoke_b,), "forecast-before-push")
    _sync(spoke_b, hub, "sender")
    _seed_common_track((spoke_a,), "forecast-outgoing")
    checked = False

    class ObservePush:
        def post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
            nonlocal checked
            if path.endswith("/push"):
                checked = True
                forecast = read_forecast(spoke_a)
                assert forecast is not None
                assert forecast.adds == 1
                conn = state_db.open_ro(client.state_db_path(spoke_a))
                try:
                    assert (
                        conn.execute(
                            "SELECT COUNT(*) FROM tracks WHERE stable_id = ?",
                            ("forecast-before-push",),
                        ).fetchone()[0]
                        == 0
                    )
                finally:
                    conn.close()
            return hub.post(path, payload)

        def get(self, path: str, params: Mapping[str, str | Sequence[str]]) -> dict[str, Any]:
            return hub.get(path, params)

    first = client.run_sync(spoke_a, "http://hub.invalid", transport=ObservePush())
    assert checked
    assert first.timings is not None and first.timings.preview_s > 0
    previous = read_forecast(spoke_a)
    second = _sync(spoke_a, hub, "receiver")
    assert second.timings is not None and second.timings.preview_s == 0
    assert read_forecast(spoke_a) == previous
