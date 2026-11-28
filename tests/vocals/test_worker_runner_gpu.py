"""GPU gate and nvidia-smi parsing for vocal_worker_runner.

[if] gpu_is_busy or read_gpu_state mis-read utilization or memory [then] the pass holds or proceeds wrongly, [else stop].
"""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import pytest

from tests.vocals.worker_runner_support import runner

pytestmark = pytest.mark.requirement("CAT-05")


def test_gpu_is_busy_trips_on_util_alone() -> None:
    reading = runner.GpuReading(utilization_pct=10, memory_used_mb=0)
    assert runner.gpu_is_busy(reading) is True


def test_gpu_is_busy_trips_on_mem_alone() -> None:
    reading = runner.GpuReading(utilization_pct=0, memory_used_mb=500)
    assert runner.gpu_is_busy(reading) is True


def test_gpu_is_busy_false_when_idle() -> None:
    reading = runner.GpuReading(utilization_pct=9, memory_used_mb=499)
    assert runner.gpu_is_busy(reading) is False


def test_gpu_is_busy_uses_supplied_thresholds() -> None:
    reading = runner.GpuReading(utilization_pct=50, memory_used_mb=2047)
    assert runner.gpu_is_busy(reading, utilization_threshold=50, memory_threshold_mb=2048)
    assert not runner.gpu_is_busy(reading, utilization_threshold=51, memory_threshold_mb=2048)


@pytest.mark.skipif(sys.platform == "win32", reason="posix shebang script stub")
def test_read_gpu_state_parses_stubbed_nvidia_smi(tmp_path: Path) -> None:
    stub = tmp_path / "fake_nvidia_smi.sh"
    stub.write_text(
        textwrap.dedent(
            """\
            #!/bin/sh
            echo "23, 1234"
            """
        ),
        encoding="utf-8",
    )
    stub.chmod(0o755)
    reading = runner.read_gpu_state(str(stub))
    assert reading.utilization_pct == 23
    assert reading.memory_used_mb == 1234


@pytest.mark.skipif(sys.platform == "win32", reason="posix shebang script stub")
def test_read_gpu_state_raises_on_nonzero_exit(tmp_path: Path) -> None:
    stub = tmp_path / "broken_nvidia_smi.sh"
    stub.write_text("#!/bin/sh\necho 'no gpu' 1>&2\nexit 1\n", encoding="utf-8")
    stub.chmod(0o755)
    with pytest.raises(RuntimeError, match="nvidia-smi failed"):
        runner.read_gpu_state(str(stub))
