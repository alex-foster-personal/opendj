"""Hermetic three-host round-table fixtures (tests only; issue #12159)."""

from __future__ import annotations

import copy
from typing import Any

from apps.analysis_bench import parity


def synthetic_host_reports(base_report: dict[str, Any]) -> dict[str, Any]:
    """Three-host fixture bundle for tests without live CI on every target."""
    arms = base_report.get("arms") or {}
    scorer_version = base_report.get("scorer_version", "?")
    bundle = base_report.get("bundle")
    shared: dict[str, Any] = {
        "scorer_version": scorer_version,
        "bundle": bundle,
        "arms": arms,
    }
    return {
        parity.HOST_MACOS_ARM64: {
            "identity": {
                "system": "darwin",
                "machine": "arm64",
                "wsl": False,
                "node": "fixture-macos",
            },
            **shared,
        },
        parity.HOST_LINUX_X86_64: {
            "identity": {
                "system": "linux",
                "machine": "x86_64",
                "wsl": False,
                "node": "fixture-linux",
            },
            **shared,
        },
        parity.HOST_WINDOWS_X86_64: {
            "identity": {
                "system": "windows",
                "machine": "x86_64",
                "wsl": False,
                "node": "fixture-windows",
            },
            **shared,
        },
    }


def attach_synthetic_hosts(report: dict[str, Any]) -> dict[str, Any]:
    """Fill every required column for hermetic round-table tests."""
    report = dict(report)
    report.setdefault("lane_table", report.get("table", ""))
    report["host_reports"] = synthetic_host_reports(report)
    report["table"] = parity.render_host_matrix_table(report)
    return report


def matching_fixture_bundle() -> dict[str, dict[str, Any]]:
    """Two independent, synthetic fixture rows with every parity metric."""
    return {
        "fixture-a": {
            "decode_fingerprint": "a" * 64,
            "sidecar": {
                "beats": [0.0, 0.5, 1.0],
                "bpm": 120.0,
                "key_camelot": "8A",
                "integrated_lufs": -14.0,
                "true_peak_dbtp": -1.0,
            },
        },
        "fixture-b": {
            "decode_fingerprint": "b" * 64,
            "sidecar": {
                "beats": [0.0, 0.25, 0.5],
                "bpm": 240.0,
                "key_openkey": "1m",
                "integrated_lufs": -12.5,
                "true_peak_dbtp": -0.5,
            },
        },
    }


def attach_matching_fixture_parity(report: dict[str, Any]) -> dict[str, Any]:
    """Attach independent three-host fixture evidence and render its PASS row."""
    report = attach_synthetic_hosts(report)
    fixtures = matching_fixture_bundle()
    for column in parity.REQUIRED_HOST_COLUMNS:
        entry = report["host_reports"][column]
        entry["decoder"] = {
            "name": "odj-audio" if column != parity.HOST_WINDOWS_X86_64 else "ffmpeg",
            "version": f"fixture-{column}-v1",
        }
        entry["fixtures"] = copy.deepcopy(fixtures)
    report["table"] = parity.render_host_matrix_table(report)
    return report
