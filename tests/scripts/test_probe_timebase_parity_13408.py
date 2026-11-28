"""Apple Silicon mach timebase conversion parity across both native metric probe copies (#13408)."""

from __future__ import annotations

import importlib
from types import ModuleType
from typing import Any

import pytest

PROBE_MODULES = (
    "apps.diagnostics.probe_native_metrics",
    "scripts.diagnostics.probe_native_metrics",
)
APPLE_SILICON_NUMER = 125
APPLE_SILICON_DENOM = 3


# ----------------------------------------------------------------- fakes


class _FakeFunction:
    """A ctypes-style bound function that accepts argtypes/restype and runs a callback."""

    def __init__(self, behaviour: Any) -> None:
        self._behaviour = behaviour

    def __call__(self, *args: Any) -> int:
        return self._behaviour(*args)


class _FakeLibrary:
    """A dylib stand-in exposing proc_pid_rusage and mach_timebase_info."""

    def __init__(self, numer: int, denom: int, status: int) -> None:
        def timebase(pointer: Any) -> int:
            info = pointer._obj
            info.numer, info.denom = numer, denom
            return status

        self.mach_timebase_info = _FakeFunction(timebase)
        self.proc_pid_rusage = _FakeFunction(lambda *_args: 0)


def _metrics_with_timebase(
    monkeypatch: pytest.MonkeyPatch, module: ModuleType, numer: int, denom: int, status: int = 0
) -> Any:
    """Build DarwinProcessMetrics from one probe copy against a fake timebase reader."""

    library = _FakeLibrary(numer, denom, status)
    monkeypatch.setattr(module.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(module.ctypes, "CDLL", lambda *_args, **_kwargs: library)
    return module.DarwinProcessMetrics()


def _native_row_record(module: ModuleType, nanoseconds_per_tick: float) -> dict[str, Any]:
    """One process_metric_record for a fixed native rusage row."""

    usage = module.RUsageInfoV4()
    usage.user_time = 24_000_000
    usage.system_time = 6_000_000
    usage.diskio_bytesread = 1_048_576
    usage.diskio_byteswritten = 2_097_152
    usage.phys_footprint = 52_428_800
    row = module.ProcessRow(pid=4242, ppid=1, pgid=4242, command="Open DJ Helper")
    return module.process_metric_record(row, "renderer", usage, nanoseconds_per_tick, 10.0, {}, {})


# ----------------------------------------------------------------- tests


@pytest.mark.parametrize("module_name", PROBE_MODULES)
def test_apple_silicon_timebase_is_125_over_3(monkeypatch: pytest.MonkeyPatch, module_name: str) -> None:
    """[if] nanoseconds per tick is not 125/3 for an Apple Silicon timebase [then] conversion is wrong, [else stop]."""

    module = importlib.import_module(module_name)
    metrics = _metrics_with_timebase(monkeypatch, module, APPLE_SILICON_NUMER, APPLE_SILICON_DENOM)
    assert metrics.nanoseconds_per_tick == pytest.approx(125 / 3)
    assert metrics.ticks_to_seconds(24_000_000) == pytest.approx(1.0)


def test_both_probe_copies_convert_the_same_native_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the installed and in-repo probe copies disagree on one native row [then] the copies have drifted, [else stop]."""

    records = []
    for module_name in PROBE_MODULES:
        module = importlib.import_module(module_name)
        metrics = _metrics_with_timebase(monkeypatch, module, APPLE_SILICON_NUMER, APPLE_SILICON_DENOM)
        records.append(_native_row_record(module, metrics.nanoseconds_per_tick))
    assert records[0] == records[1]
    assert records[0]["cpu_seconds_total"] == pytest.approx(1.25)


@pytest.mark.parametrize("module_name", PROBE_MODULES)
@pytest.mark.parametrize(("denom", "status"), [(0, 0), (3, 1)])
def test_invalid_timebase_makes_probe_unavailable(
    monkeypatch: pytest.MonkeyPatch, module_name: str, denom: int, status: int
) -> None:
    """[if] a reader with a zero denominator or failing timebase call still builds [then] it reports bogus CPU, [else stop]."""

    module = importlib.import_module(module_name)
    with pytest.raises(module.ProbeUnavailable, match="mach_timebase_info failed"):
        _metrics_with_timebase(monkeypatch, module, APPLE_SILICON_NUMER, denom, status)
