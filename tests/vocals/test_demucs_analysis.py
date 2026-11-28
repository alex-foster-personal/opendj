"""Demucs worker outcome: completed separation vs unavailable / fabricated empty.

[if] unavailable demucs is published as empty analysis [then] tests fail closed, [else stop].
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from apps.vocals import attempts as vattempts
from apps.vocals import cache as vcache
from apps.vocals import demucs as vdemucs
from apps.vocals.cli_library import Ctx, classify, load_tracks
from apps.vocals.cli_worker import WorkerUnavailableError

pytest_plugins = ["tests.vocals.test_cli_queue"]

pytestmark = pytest.mark.requirement("VOCALS-13485")


def _completed_payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema": vcache.VOCAL_CACHE_SCHEMA,
        "source": vcache.VOCAL_CACHE_SOURCE,
        "fps": 2.0,
        "duration_s": 120.0,
        "coverage_pct": 41.7,
        "regions": [
            {"start_s": 10.0, "end_s": 60.0, "confidence": 0.84},
        ],
        "params": {
            "model": vdemucs.MODEL_NAME,
            "hop_s": 0.5,
            "on_ratio": 0.1,
            "off_ratio": 0.05,
        },
        "device": "cpu",
        "timings": {"load_s": 1.2, "separate_s": 42.0},
        "source_sample_rate": 44100,
        "analysis_sample_rate": 44100,
    }
    base.update(overrides)
    return base


def test_completed_demucs_analysis_with_regions_is_publishable() -> None:
    """[if] demucs completes with regions [then] classify says completed and publish passes, [else stop]."""
    payload = _completed_payload()
    outcome = vdemucs.classify_worker_result(payload)
    assert outcome.kind == "completed"
    vdemucs.assert_publishable_worker_result(payload)
    assert vdemucs.is_empty_but_completed(payload) is False


def test_completed_demucs_analysis_may_have_empty_regions() -> None:
    """[if] demucs finds zero regions [then] empty payload is still completed and publishable, [else stop]."""
    payload = _completed_payload(regions=[], coverage_pct=0.0)
    outcome = vdemucs.classify_worker_result(payload)
    assert outcome.kind == "completed"
    vdemucs.assert_publishable_worker_result(payload)
    assert vdemucs.is_empty_but_completed(payload) is True


def test_unavailable_demucs_is_not_an_empty_analysis(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] demucs is unavailable [then] outcome is unavailable not empty analysis, [else stop]."""
    exc = WorkerUnavailableError("no worker")
    outcome = vdemucs.outcome_from_exception(exc)
    assert outcome.kind == "unavailable"
    assert outcome.payload is None
    assert outcome.error_type == "WorkerUnavailableError"

    fabricated = {
        "schema": vcache.VOCAL_CACHE_SCHEMA,
        "source": vcache.VOCAL_CACHE_SOURCE,
        "fps": 2.0,
        "duration_s": 100.0,
        "coverage_pct": 0.0,
        "regions": [],
        "params": {"hop_s": 0.5},
    }
    assert vdemucs.classify_worker_result(fabricated).kind == "unavailable"
    with pytest.raises(vdemucs.DemucsUnavailableError):
        vdemucs.assert_publishable_worker_result(fabricated)

    from apps.vocals import cli as vcli

    ctx = Ctx(data_dir=data_dir)
    tracks = load_tracks(ctx, None)
    classify(ctx, tracks)
    tr = next(t for t in tracks if t.stable_id == "todoB")
    monkeypatch.setattr(vcli, "run_worker", lambda _p, _t: fabricated)
    with pytest.raises(vdemucs.DemucsUnavailableError):
        vcli._process_one(ctx, tr, "[test]")
    assert not vcache.cache_path(data_dir, tr.stable_id).is_file()
    vattempts.record_failure(data_dir, tr.stable_id, vdemucs.DemucsUnavailableError("stub"))
    assert vattempts.load_failure(data_dir, tr.stable_id) is not None


def test_failed_analysis_read_by_caller_is_named(data_dir: Path) -> None:
    """[if] a failed analysis is read [then] caller sees a named error_type, [else stop]."""
    vattempts.record_failure(
        data_dir,
        "todoA",
        vdemucs.DemucsUnavailableError("demucs did not run"),
    )
    failed = vattempts.load_failure(data_dir, "todoA")
    assert failed is not None
    assert failed.error_type == "DemucsUnavailableError"
    vattempts.record_failure(data_dir, "todoB", WorkerUnavailableError("preflight"))
    named = vattempts.load_failure(data_dir, "todoB")
    assert named is not None
    assert named.error_type == "WorkerUnavailableError"
