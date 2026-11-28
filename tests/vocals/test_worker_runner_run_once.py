"""run_once, run_loop, and duty-cycle control flow for vocal_worker_runner.

[if] STOP sentinel GPU gate duty cycle or poll validation fails [then] run_once or run_loop mis-processes inbox, [else stop].
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.vocals.worker_runner_support import make_inbox_file, runner, worker_result

pytestmark = pytest.mark.requirement("CAT-05")


def test_run_once_stop_sentinel_skips_before_processing(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    outbox = tmp_path / "outbox"
    logs = tmp_path / "logs"
    audio = make_inbox_file(inbox)
    (tmp_path / "STOP").write_text("", encoding="utf-8")

    calls: list[Path] = []

    def _track_call(p: Path) -> dict[str, Any]:
        calls.append(p)
        return worker_result()

    processed = runner.run_once(
        inbox,
        outbox,
        logs,
        "cpu",
        gpu_gate=False,
        run_worker_fn=_track_call,
    )
    assert processed == 0
    assert calls == []
    assert audio.exists(), "file must be left untouched when STOP is present"


def test_run_once_holds_when_gpu_busy(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    outbox = tmp_path / "outbox"
    logs = tmp_path / "logs"
    audio = make_inbox_file(inbox)

    calls: list[Path] = []

    def _track_call(p: Path) -> dict[str, Any]:
        calls.append(p)
        return worker_result()

    busy_reading = runner.GpuReading(utilization_pct=99, memory_used_mb=9000)
    processed = runner.run_once(
        inbox,
        outbox,
        logs,
        "cpu",
        gpu_gate=True,
        gpu_reader=lambda: busy_reading,
        run_worker_fn=_track_call,
    )
    assert processed == 0
    assert calls == []
    assert audio.exists()
    log_text = (logs / "worker.log").read_text(encoding="utf-8")
    assert "hold:" in log_text


def test_run_once_proceeds_when_gpu_idle(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    outbox = tmp_path / "outbox"
    logs = tmp_path / "logs"
    audio = make_inbox_file(inbox)

    idle_reading = runner.GpuReading(utilization_pct=0, memory_used_mb=0)
    processed = runner.run_once(
        inbox,
        outbox,
        logs,
        "cpu",
        gpu_gate=True,
        gpu_reader=lambda: idle_reading,
        run_worker_fn=lambda p: worker_result(),
    )
    assert processed == 1
    assert not audio.exists()
    assert (outbox / "track.json").is_file()


def test_run_once_processes_a_one_file_inbox_end_to_end(tmp_path: Path) -> None:
    """The full acceptance scenario: one file in, worker stubbed, outbox
    JSON with worker metadata out, input gone, done: logged."""
    inbox = tmp_path / "inbox"
    outbox = tmp_path / "outbox"
    logs = tmp_path / "logs"
    audio = make_inbox_file(inbox, "onlyfile.wav")

    processed = runner.run_once(
        inbox,
        outbox,
        logs,
        "cpu",
        gpu_gate=False,
        run_worker_fn=lambda p: worker_result(),
    )
    assert processed == 1
    assert not audio.exists()
    assert not any(inbox.iterdir()), "inbox should be empty after processing"

    import json

    payload = json.loads((outbox / "onlyfile.json").read_text(encoding="utf-8"))
    assert set(payload["worker"]) == {"script_sha256", "host", "device_used"}
    assert "done: onlyfile" in (logs / "worker.log").read_text(encoding="utf-8")


def test_run_once_resource_percent_sleeps_to_enforce_duty_cycle(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    outbox = tmp_path / "outbox"
    logs = tmp_path / "logs"
    make_inbox_file(inbox)
    resource_file = tmp_path / "RESOURCE_PERCENT"
    resource_file.write_text("50\n", encoding="utf-8")
    now = [10.0]
    sleeps: list[float] = []

    def _worker(_: Path) -> dict[str, Any]:
        now[0] += 4.0
        return worker_result()

    processed = runner.run_once(
        inbox,
        outbox,
        logs,
        "cpu",
        gpu_gate=False,
        run_worker_fn=_worker,
        resource_percent_file=resource_file,
        clock_fn=lambda: now[0],
        sleep_fn=sleeps.append,
    )

    assert processed == 1
    assert sleeps == [1.0, 1.0, 1.0, 1.0]


@pytest.mark.parametrize("value", ["0", "101", "not-an-integer", "50.5"])
def test_run_once_rejects_invalid_resource_percent_before_work(
    tmp_path: Path,
    value: str,
) -> None:
    inbox = tmp_path / "inbox"
    resource_file = tmp_path / "RESOURCE_PERCENT"
    make_inbox_file(inbox)
    resource_file.write_text(value, encoding="utf-8")

    with pytest.raises(ValueError, match="resource percent"):
        runner.run_once(
            inbox,
            tmp_path / "outbox",
            tmp_path / "logs",
            "cpu",
            gpu_gate=False,
            resource_percent_file=resource_file,
        )


def test_run_once_stop_sentinel_interrupts_duty_sleep(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    make_inbox_file(inbox)
    resource_file = tmp_path / "RESOURCE_PERCENT"
    resource_file.write_text("50", encoding="utf-8")
    now = [0.0]
    sleeps: list[float] = []

    def _sleep(duration: float) -> None:
        sleeps.append(duration)
        (tmp_path / "STOP").write_text("", encoding="utf-8")

    def _worker(_: Path) -> dict[str, Any]:
        now[0] += 3.0
        return worker_result()

    processed = runner.run_once(
        inbox,
        tmp_path / "outbox",
        tmp_path / "logs",
        "cpu",
        gpu_gate=False,
        run_worker_fn=_worker,
        resource_percent_file=resource_file,
        clock_fn=lambda: now[0],
        sleep_fn=_sleep,
    )

    assert processed == 1
    assert sleeps == [1.0]


def test_run_loop_stop_sentinel_interrupts_empty_poll_sleep(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    sleeps: list[float] = []

    def _sleep(duration: float) -> None:
        sleeps.append(duration)
        (tmp_path / "STOP").write_text("", encoding="utf-8")

    runner.run_loop(
        inbox,
        tmp_path / "outbox",
        tmp_path / "logs",
        "cpu",
        gpu_gate=False,
        poll_seconds=60,
        sleep_fn=_sleep,
    )

    assert sleeps == [1.0]


@pytest.mark.parametrize("value", [0.0, -1.0, float("nan"), float("inf")])
def test_run_loop_rejects_invalid_poll_seconds_before_scanning(
    tmp_path: Path,
    value: float,
) -> None:
    with pytest.raises(ValueError, match="poll seconds must be positive and finite"):
        runner.run_loop(
            tmp_path / "inbox",
            tmp_path / "outbox",
            tmp_path / "logs",
            "cpu",
            gpu_gate=False,
            poll_seconds=value,
        )
