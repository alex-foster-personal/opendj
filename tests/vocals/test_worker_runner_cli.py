"""CLI parser, main(), and Windows wrapper contract for vocal_worker_runner.

[if] the CLI parser main or Windows wrapper contract drifts [then] farm launch or resource controls break, [else stop].
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tests.vocals.worker_runner_support import runner

pytestmark = pytest.mark.requirement("CAT-05")


def test_build_parser_rejects_once_and_loop_together(tmp_path: Path) -> None:
    parser = runner.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(
            [
                "--inbox",
                str(tmp_path / "in"),
                "--outbox",
                str(tmp_path / "out"),
                "--logs",
                str(tmp_path / "logs"),
                "--once",
                "--loop",
            ]
        )


def test_build_parser_defaults(tmp_path: Path) -> None:
    parser = runner.build_parser()
    args = parser.parse_args(
        [
            "--inbox",
            str(tmp_path / "in"),
            "--outbox",
            str(tmp_path / "out"),
            "--logs",
            str(tmp_path / "logs"),
        ]
    )
    assert args.device == "auto"
    assert args.gpu_gate is False
    assert args.loop is False
    assert args.poll_seconds == runner.DEFAULT_POLL_SECONDS


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "-inf"])
def test_build_parser_rejects_non_positive_or_non_finite_poll_seconds(
    tmp_path: Path,
    value: str,
) -> None:
    parser = runner.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(
            [
                "--inbox",
                str(tmp_path / "in"),
                "--outbox",
                str(tmp_path / "out"),
                "--logs",
                str(tmp_path / "logs"),
                "--loop",
                "--poll-seconds",
                value,
            ]
        )


def test_build_parser_accepts_resource_and_gpu_gate_thresholds(tmp_path: Path) -> None:
    args = runner.build_parser().parse_args(
        [
            "--inbox",
            str(tmp_path / "in"),
            "--outbox",
            str(tmp_path / "out"),
            "--logs",
            str(tmp_path / "logs"),
            "--gpu-utilization-threshold",
            "50",
            "--gpu-memory-threshold-mb",
            "2048",
            "--resource-percent-file",
            str(tmp_path / "RESOURCE_PERCENT"),
        ]
    )
    assert args.gpu_utilization_threshold == 50
    assert args.gpu_memory_threshold_mb == 2048
    assert args.resource_percent_file == tmp_path / "RESOURCE_PERCENT"


def test_main_rejects_missing_resource_percent_file_before_empty_inbox_loop(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="resource percent"):
        runner.main(
            [
                "--inbox",
                str(tmp_path / "inbox"),
                "--outbox",
                str(tmp_path / "outbox"),
                "--logs",
                str(tmp_path / "logs"),
                "--resource-percent-file",
                str(tmp_path / "missing-resource-percent"),
                "--loop",
            ]
        )


def test_run_worker_cmd_sets_explicit_resource_controls() -> None:
    scripts_dir = Path(__file__).parents[2] / "scripts"
    wrapper = (scripts_dir / "run_worker.cmd").read_text(
        encoding="utf-8",
    )
    hidden_runner = (scripts_dir / "run_worker_hidden.vbs").read_text(
        encoding="utf-8",
    )
    assert r"set BENCH_PYTHON=D:\tmp\demucs-bench\.venv\Scripts\python.exe" in wrapper
    assert r"set HF_HOME=D:\tmp\demucs-bench\hf-home" in wrapper
    assert r"set MDT_PATH_MAP=D:\mdt-data\path-map.json" in wrapper
    assert r"set MDT_FFMPEG=D:\tools\ffmpeg\bin\ffmpeg.exe" in wrapper
    assert "set OMP_NUM_THREADS=3" in wrapper
    assert "set MKL_NUM_THREADS=3" in wrapper
    assert "set OPENBLAS_NUM_THREADS=3" in wrapper
    assert 'cd /d "%REPO_ROOT%" || exit /b 1' in wrapper
    assert '"%BENCH_PYTHON%" -m scripts.vocal_worker_runner' in wrapper
    assert "--windows-below-normal" in wrapper
    assert "--cpu-affinity-mask 0x07" in wrapper
    assert "start " not in wrapper.lower()
    assert "exit /b %ERRORLEVEL%" in wrapper
    assert "--gpu-utilization-threshold 50" in wrapper
    assert "--gpu-memory-threshold-mb 2048" in wrapper
    assert '--resource-percent-file "%RESOURCE_PERCENT_FILE%"' in wrapper
    assert "wscript.exe D:\\demucs-work\\run_worker_hidden.vbs" in wrapper
    assert "cmd /c D:\\demucs-work\\run_worker.cmd" not in wrapper
    assert "shell.Run(command, 0, True)" in hidden_runner
    assert "D:\\demucs-work\\run_worker.cmd" in hidden_runner


def test_build_parser_accepts_windows_process_resource_controls(tmp_path: Path) -> None:
    args = runner.build_parser().parse_args(
        [
            "--inbox",
            str(tmp_path / "in"),
            "--outbox",
            str(tmp_path / "out"),
            "--logs",
            str(tmp_path / "logs"),
            "--windows-below-normal",
            "--cpu-affinity-mask",
            "0x07",
        ]
    )
    assert args.windows_below_normal is True
    assert args.cpu_affinity_mask == 7


@pytest.mark.skipif(os.name != "nt", reason="Windows process controls only")
def test_windows_resource_controls_apply_in_isolated_subprocess() -> None:
    repo_root = Path(__file__).parents[2]
    child_code = textwrap.dedent(
        """
        import ctypes
        from ctypes import wintypes
        from scripts.vocal_worker_runner import _apply_windows_resource_controls

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.GetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t)]
        kernel32.GetProcessAffinityMask.restype = wintypes.BOOL
        process_mask = ctypes.c_size_t()
        system_mask = ctypes.c_size_t()
        if not kernel32.GetProcessAffinityMask(kernel32.GetCurrentProcess(), ctypes.byref(process_mask), ctypes.byref(system_mask)):
            raise ctypes.WinError(ctypes.get_last_error())
        _apply_windows_resource_controls(below_normal=True, cpu_affinity_mask=process_mask.value)
        print("resource-controls-ok")
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", child_code],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "resource-controls-ok"
