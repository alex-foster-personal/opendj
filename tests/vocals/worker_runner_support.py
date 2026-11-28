"""Shared helpers for vocal_worker_runner control-flow tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import scripts.vocal_worker_runner as runner


def make_inbox_file(inbox: Path, name: str = "track.wav") -> Path:
    inbox.mkdir(parents=True, exist_ok=True)
    p = inbox / name
    p.write_bytes(b"not real audio -- worker is stubbed in these tests")
    return p


def worker_result(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema": 1,
        "source": "demucs-htdemucs",
        "fps": 2.0,
        "duration_s": 10.0,
        "coverage_pct": 40.0,
        "regions": [{"start_s": 1.0, "end_s": 5.0, "confidence": 0.7}],
        "params": {"hop_s": 0.5},
        "device": "cpu",
    }
    base.update(overrides)
    return base


__all__ = ["make_inbox_file", "runner", "worker_result"]
