"""Recording minutes left on disk from the output file's measured growth (#15536)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.sets.disk_estimate import DiskEstimator

FREE = 1_058_400_000


class _FakeDisk:
    def __init__(self) -> None:
        self.now = 0.0
        self.size: int | None = 0

    def clock(self) -> float:
        return self.now

    def disk_usage(self, _path: Path) -> SimpleNamespace:
        return SimpleNamespace(free=FREE)

    def size_of(self, _path: Path) -> int | None:
        return self.size


def _estimator(disk: _FakeDisk, tmp_path: Path) -> DiskEstimator:
    return DiskEstimator(tmp_path / "master.wav", clock=disk.clock, disk_usage=disk.disk_usage, size_of=disk.size_of)


def test_minutes_left_from_measured_file_growth(tmp_path: Path) -> None:
    """[if] the file grows 1,764,000 bytes per 10 s with 1,058,400,000 free [then] about 100 minutes are left, [else stop]."""
    disk = _FakeDisk()
    estimator = _estimator(disk, tmp_path)
    estimator.sample()
    disk.now += 10.0
    disk.size = 1_764_000
    estimate = estimator.sample()
    assert estimate.disk_free_bytes == FREE
    assert estimate.disk_minutes_left == pytest.approx(100.0, rel=0.1)


def test_minutes_left_unknown_until_the_file_grows(tmp_path: Path) -> None:
    """[if] one sample was taken or the file has not grown [then] minutes left is None and free space is reported, [else stop]."""
    disk = _FakeDisk()
    disk.size = 500
    estimator = _estimator(disk, tmp_path)
    first = estimator.sample()
    assert first.disk_minutes_left is None
    assert first.disk_free_bytes == FREE
    disk.now += 10.0
    second = estimator.sample()
    assert second.disk_minutes_left is None
    assert second.disk_free_bytes == FREE


def test_missing_output_file_reports_free_space_without_raising(tmp_path: Path) -> None:
    """[if] the output file does not exist yet [then] sample returns free space and None minutes, [else stop]."""
    estimator = DiskEstimator(tmp_path / "not-yet.wav", clock=lambda: 0.0)
    estimate = estimator.sample()
    assert estimate.disk_minutes_left is None
    assert estimate.disk_free_bytes > 0


@pytest.mark.requirement("SET-16084")
def test_write_rate_spans_the_last_thirty_seconds(tmp_path: Path) -> None:
    """[if] samples at 0, 10, 20 and 40 s show the file growing [then] the rate runs from the 10 s sample, [else stop]."""
    disk = _FakeDisk()
    estimator = _estimator(disk, tmp_path)
    for now, size in ((0.0, 0), (10.0, 1_000), (20.0, 2_000), (40.0, 6_000)):
        disk.now, disk.size = now, size
        estimate = estimator.sample()
    assert estimate.write_rate_bytes_s == pytest.approx(5_000 / 30)
    assert estimate.disk_minutes_left == pytest.approx(FREE / (5_000 / 30) / 60)


@pytest.mark.requirement("SET-16084")
def test_free_space_is_read_at_most_once_per_ten_seconds(tmp_path: Path) -> None:
    """[if] fifty status reads land within ten seconds [then] disk_usage runs once, then again at 10 s, [else stop]."""
    disk = _FakeDisk()
    calls: list[Path] = []

    def counted_usage(path: Path) -> SimpleNamespace:
        calls.append(path)
        return SimpleNamespace(free=FREE)

    estimator = DiskEstimator(tmp_path / "master.wav", clock=disk.clock, disk_usage=counted_usage, size_of=disk.size_of)
    for step in range(50):
        disk.now = step * 0.19
        estimator.sample()
    assert len(calls) == 1
    disk.now = 10.0
    estimator.sample()
    assert calls == [tmp_path, tmp_path]
