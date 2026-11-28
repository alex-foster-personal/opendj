"""Tests for :mod:`scripts.perf.electron_hmr_probe` with a fake clock and a fake console wait (#15488)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.perf import electron_hmr_probe as probe

FIXTURE = b"<script>\n  let x = 1;\n</script>\n<p>{x}</p>\n"


class _FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _fixture(tmp_path: Path) -> Path:
    path = tmp_path / "HmrProbe.svelte"
    path.write_bytes(FIXTURE)
    return path


def test_summary_is_median_and_max_of_the_trials(tmp_path: Path) -> None:
    """[if] three trials see the update after 40, 60 and 50 ms [then] median_ms is 50 and max_ms is 60, [else stop]."""
    clock = _FakeClock()
    delays = iter([0.040, 0.060, 0.050])
    fixture = _fixture(tmp_path)
    markers: list[bytes] = []

    def wait(timeout_s: float) -> str:
        markers.append(fixture.read_bytes())
        clock.now += next(delays)
        return probe.HOT_UPDATED

    summary = probe.run_trials(fixture, 3, wait, clock)
    assert summary == {"trials": 3, "median_ms": 50, "max_ms": 60}
    assert [m.endswith(f"<!-- hmr-probe {n} -->\n".encode()) for n, m in enumerate(markers, start=1)] == [True] * 3
    assert fixture.read_bytes() == FIXTURE


def test_a_timeout_propagates_and_the_fixture_is_restored(tmp_path: Path) -> None:
    """[if] the wait raises TimeoutError on trial 2 [then] the error propagates and the fixture bytes are the original, [else stop]."""
    clock = _FakeClock()
    calls = iter([None, TimeoutError("no console line containing '[vite] hot updated'")])
    fixture = _fixture(tmp_path)

    def wait(timeout_s: float) -> None:
        outcome = next(calls)
        if isinstance(outcome, Exception):
            raise outcome
        clock.now += 0.05

    with pytest.raises(TimeoutError):
        probe.run_trials(fixture, 3, wait, clock)
    assert fixture.read_bytes() == FIXTURE


def test_cli_without_a_cdp_port_names_the_env_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] neither --cdp-port nor OPENDJ_REMOTE_DEBUGGING_PORT is set [then] the CLI exits non-zero naming the variable, [else stop]."""
    monkeypatch.delenv("OPENDJ_REMOTE_DEBUGGING_PORT", raising=False)
    status = probe.main(["--fixture", str(_fixture(tmp_path))])
    assert status != 0
    assert "OPENDJ_REMOTE_DEBUGGING_PORT" in capsys.readouterr().err
