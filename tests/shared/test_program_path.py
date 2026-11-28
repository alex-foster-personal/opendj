"""The apps-side PATH lookup returns a program's path or raises the caller's own error."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from apps.shared.program_path import require_on_path

_POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="POSIX exec bits; Windows resolves via PATHEXT")


class _ProbeError(Exception):
    """Test-only exception so require_on_path is not tied to one type."""


def _fake_tool(directory: Path, name: str = "probe-tool") -> Path:
    """Write an executable stub named ``name`` into ``directory`` and return it."""
    directory.mkdir(parents=True, exist_ok=True)
    tool = directory / name
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(0o755)
    return tool


def test_require_on_path_returns_the_interpreter(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] PATH holds only the interpreter dir [then] its binary is returned, [else stop]."""
    interpreter = Path(sys.executable)
    monkeypatch.setenv("PATH", str(interpreter.parent))
    assert os.path.samefile(require_on_path(interpreter.name, _ProbeError, "probe"), interpreter)


def test_require_on_path_raises_caller_exception_with_message(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] the program is absent from PATH [then] the caller's exception and exact message are raised, [else stop]."""
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(_ProbeError, match=r"^git is not on PATH, so lineage cannot be stated$"):
        require_on_path("git", _ProbeError, "git is not on PATH, so lineage cannot be stated")


@_POSIX_ONLY
def test_require_on_path_empty_entry_skips_working_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] an empty PATH entry precedes an absolute one [then] the absolute tool wins over the cwd copy, [else stop]."""
    _fake_tool(tmp_path)
    tool = _fake_tool(tmp_path / "abs")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", os.pathsep + str(tool.parent))
    assert require_on_path(tool.name, _ProbeError, "probe") == str(tool)


@_POSIX_ONLY
def test_require_on_path_only_empty_entries_raise(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] PATH has only empty entries and the cwd holds the tool [then] the caller's error is raised, [else stop]."""
    _fake_tool(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", os.pathsep)
    with pytest.raises(_ProbeError, match=r"^probe-tool is not on PATH$"):
        require_on_path("probe-tool", _ProbeError, "probe-tool is not on PATH")
