"""Portable progress path for the CloudSync deep-sim sampler (issue #16142)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from tests.cloudsync import sim_deep_profile
from tests.cloudsync.sim_deep_profile import PROGRESS_PATH_ENV, DeepSimDiagnostics, resolve_progress_path


@pytest.fixture
def platform_tempdir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.delenv(PROGRESS_PATH_ENV, raising=False)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def test_env_override_wins(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target = tmp_path / "custom" / "progress.jsonl"
    monkeypatch.setenv(PROGRESS_PATH_ENV, str(target))
    assert resolve_progress_path() == target


def test_default_follows_platform_tempdir(platform_tempdir: Path) -> None:
    expected = platform_tempdir / f"cloudsync-deep-sim-progress-{os.getpid()}.jsonl"
    assert resolve_progress_path() == expected


def test_default_without_tmpdir_uses_platform_resolver(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PROGRESS_PATH_ENV, raising=False)
    monkeypatch.delenv("TMPDIR", raising=False)
    monkeypatch.setattr(tempfile, "tempdir", None)
    assert resolve_progress_path().parent == Path(tempfile.gettempdir())


def test_diagnostics_creates_missing_parent(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "dir" / "progress.jsonl"
    DeepSimDiagnostics(target)
    assert target.parent.is_dir()


def test_module_has_no_literal_tmp() -> None:
    source = Path(sim_deep_profile.__file__).read_text(encoding="utf-8")
    assert '"/tmp"' not in source and "'/tmp'" not in source
