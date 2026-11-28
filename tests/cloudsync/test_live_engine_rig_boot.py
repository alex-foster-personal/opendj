"""Bounded retry when a real-engine uvicorn thread dies before startup (issue #11375).

[if] a two-engine live-lock probe loses one uvicorn startup [then] it retries on a fresh socket, [else stop].
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from apps.shared.sync_runtime_gates import any_deck_playing
from tests.cloudsync.live_engine_rig import (
    boot_real_engine_retrying,
    shutdown_real_engine,
)
from tests.cloudsync.test_cli_sync_live_deck_gate import _run_two_engine_probe
from tests.waits import start_uvicorn_in_thread, uvicorn_startup_thread_died

pytestmark = pytest.mark.requirement("CLOUDSYNC-14")

_STARTUP_DEATH = RuntimeError("the real engine: the server thread exited during startup")


def _one_shot_uvicorn_death(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the next :func:`start_uvicorn_in_thread` call die like a bind race."""
    real_start = start_uvicorn_in_thread
    used = {"done": False}

    def _once(*args: Any, **kwargs: Any) -> tuple[uvicorn.Server, Any]:
        if not used["done"]:
            used["done"] = True
            raise _STARTUP_DEATH
        return real_start(*args, **kwargs)

    monkeypatch.setattr("tests.cloudsync.live_engine_rig.start_uvicorn_in_thread", _once)


def _wrap_second_boot_retry(
    monkeypatch: pytest.MonkeyPatch,
    *,
    on_second: Callable[[pytest.MonkeyPatch], None] | None = None,
) -> dict[str, int]:
    """Count :func:`boot_real_engine_retrying` calls; optionally perturb the second."""
    counts = {"boots": 0}
    real_retry = boot_real_engine_retrying

    def _wrapped(data_dir: Path, mp: pytest.MonkeyPatch, *, attempts: int = 3) -> tuple[Any, Any, Any, Any]:
        counts["boots"] += 1
        if counts["boots"] == 2 and on_second is not None:
            on_second(mp)
        return real_retry(data_dir, mp, attempts=attempts)

    monkeypatch.setattr("tests.cloudsync.test_cli_sync_live_deck_gate.boot_real_engine_retrying", _wrapped)
    return counts


def test_uvicorn_startup_thread_died_recognizes_the_waits_runtime_error() -> None:
    """[if] startup waits see a dead server thread [then] the failure is retryable, [else stop]."""
    assert uvicorn_startup_thread_died(_STARTUP_DEATH)
    assert not uvicorn_startup_thread_died(RuntimeError("bind failed"))


def test_boot_real_engine_retrying_survives_one_startup_thread_death(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] boot_real_engine's uvicorn thread dies before startup_complete [then] it retries, [else stop]."""
    data_dir = tmp_path / "engine-data"
    calls = {"n": 0}
    real_start = start_uvicorn_in_thread

    def _flaky_start(*args: Any, **kwargs: Any) -> tuple[uvicorn.Server, Any]:
        calls["n"] += 1
        if calls["n"] == 1:
            raise _STARTUP_DEATH
        return real_start(*args, **kwargs)

    monkeypatch.setattr("tests.cloudsync.live_engine_rig.start_uvicorn_in_thread", _flaky_start)
    app, server, thread, lock = boot_real_engine_retrying(data_dir, monkeypatch, attempts=2)
    try:
        assert calls["n"] == 2
        assert lock.held
    finally:
        shutdown_real_engine(server, thread, lock)


def test_two_engine_probe_succeeds_after_data_dir_startup_miss(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the live-lock probe's second engine misses once on startup [then] the probe still runs, [else stop]."""
    _wrap_second_boot_retry(monkeypatch, on_second=lambda mp: _one_shot_uvicorn_death(mp))
    mirror = _run_two_engine_probe(tmp_path, monkeypatch, override_playing=True, data_dir_playing=False)
    assert mirror is not None
    assert any_deck_playing(mirror)


def test_two_engine_probe_releases_both_locks_after_data_dir_startup_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the second engine boot retries after a startup miss [then] both locks are released, [else stop]."""
    released: list[bool] = []
    real_shutdown = shutdown_real_engine

    def _recording_shutdown(server: Any, thread: Any, lock: Any) -> None:
        real_shutdown(server, thread, lock)
        released.append(not lock.held)

    monkeypatch.setattr(
        "tests.cloudsync.test_cli_sync_live_deck_gate.shutdown_real_engine",
        _recording_shutdown,
    )
    _wrap_second_boot_retry(monkeypatch, on_second=lambda mp: _one_shot_uvicorn_death(mp))
    _run_two_engine_probe(tmp_path, monkeypatch, override_playing=False, data_dir_playing=False)
    assert released == [True, True]


def test_override_playing_deck_survives_a_data_dir_startup_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the override engine is playing after a data-dir boot retry [then] the CLI sees it, [else stop]."""
    _wrap_second_boot_retry(monkeypatch, on_second=lambda mp: _one_shot_uvicorn_death(mp))
    mirror = _run_two_engine_probe(tmp_path, monkeypatch, override_playing=True, data_dir_playing=False)
    assert mirror is not None and any_deck_playing(mirror)
