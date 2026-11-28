"""PERF-DRAIN-9996: the ahead-analysis status reports tracks per minute per phase."""

from __future__ import annotations

import json
from pathlib import Path

from apps.webui.server import ahead_analysis as aa
from apps.webui.server.ahead_analysis_records import THROUGHPUT_RING_SIZE, ThroughputRing
from scripts.perf import analysis_throughput
from tests.health_lights.test_ahead_analysis import World


class FakeClock:
    """A settable clock in seconds."""

    def __init__(self) -> None:
        """Start at zero."""
        self.now = 0.0

    def __call__(self) -> float:
        """The current fake time."""
        return self.now


def _drain(clock: FakeClock) -> aa.AheadDrain:
    """A drain over an empty in-memory world on the fake clock."""
    return aa.AheadDrain(World([]).drain().sources, clock=clock, monotonic=clock)


def test_status_throughput_rate_median_and_quiet_phase() -> None:
    """12 completions in 6 minutes read 2.0 per minute; a quiet phase reads 0.0 and keeps its total."""
    clock = FakeClock()
    drain = _drain(clock)
    walls = [100.0, 300.0, 200.0, 50.0, 400.0, 250.0, 150.0, 350.0, 120.0, 80.0, 500.0, 220.0]
    for i, wall in enumerate(walls, start=1):
        clock.now = 30.0 * i
        drain._throughput.record("1", clock.now, wall)
    row = drain.status().throughput["1"]
    assert row["tracks_per_min_10m"] == 2.0
    assert row["p50_wall_ms"] == 210.0
    assert row["completed_total"] == 12

    clock.now += 601.0
    quiet = drain.status().throughput["1"]
    assert quiet["tracks_per_min_10m"] == 0.0
    assert quiet["completed_total"] == 12


def test_ring_never_exceeds_its_size() -> None:
    """The 501st completion of a phase evicts its oldest; the lifetime total still counts it."""
    ring = ThroughputRing(started_at=0.0)
    for i in range(THROUGHPUT_RING_SIZE + 1):
        ring.record("strip", float(i), float(i))
    assert len(ring.entries["strip"]) == THROUGHPUT_RING_SIZE
    assert ring.entries["strip"][0] == (1.0, 1.0)
    assert ring.summary(now=float(THROUGHPUT_RING_SIZE))["strip"]["completed_total"] == THROUGHPUT_RING_SIZE + 1


def test_a_busy_phase_does_not_push_a_slow_phase_out() -> None:
    """12 slow completions keep reading 2.0 per minute after a fast phase records a full ring."""
    ring = ThroughputRing(started_at=0.0)
    for i in range(1, 13):
        ring.record("1", 30.0 * i, 100.0)
    for i in range(THROUGHPUT_RING_SIZE * 2):
        ring.record("strip", 359.0 + i * 0.0005, 5.0)
    row = ring.summary(now=360.0)["1"]
    assert row["tracks_per_min_10m"] == 2.0
    assert row["p50_wall_ms"] == 100.0


def test_a_full_phase_history_measures_over_its_own_span() -> None:
    """600 completions in one minute read about 600 per minute, not 500 (the ring size)."""
    ring = ThroughputRing(started_at=0.0)
    for i in range(600):
        ring.record("strip", 0.1 * (i + 1), 5.0)
    rate = ring.summary(now=60.0)["strip"]["tracks_per_min_10m"]
    assert abs(rate - 600.0) < 6.0


def test_drain_records_strip_and_lane_completions_into_coverage() -> None:
    """A real drain run fills the ring per phase, and the coverage route body carries it."""
    world = World(["a", "b"])
    drain = world.drain()
    for _ in range(50):
        if drain.tick() == "green":
            break
    throughput = drain.coverage()["throughput"]
    assert throughput[aa.STRIP_LANE]["completed_total"] == 2
    for lane, _backend in aa.LANE_ORDER:
        assert throughput[lane]["completed_total"] == 2


def test_script_prints_one_row_per_phase(tmp_path: Path) -> None:
    """The capture script reads a saved coverage JSON and prints each phase's rate."""
    saved = tmp_path / "coverage.json"
    saved.write_text(
        json.dumps(
            {
                "throughput": {
                    "strip": {"tracks_per_min_10m": 2.0, "p50_wall_ms": 210.0, "completed_total": 12},
                }
            }
        ),
        encoding="utf-8",
    )
    table = analysis_throughput.format_table(analysis_throughput.read_status(None, saved))
    assert "strip" in table
    assert "2.00" in table
    assert "210" in table
