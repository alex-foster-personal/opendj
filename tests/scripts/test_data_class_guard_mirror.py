"""The data-class push guard also compares the ignored-paths json mirror with .gitignore (#15806)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.sync_hub.data_classes import IGNORED_ARTIFACT, parse_gitignore, render_ignored_artifact
from scripts import data_class_guard

REGEN = "uv run python -m apps.sync_hub.data_classes --markdown"
TINY_GITIGNORE = "# cloudsync: build_output\n.x/\n"


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def test_a_stale_ignored_mirror_fails_with_the_regen_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """if a mirror missing rows exits 0 or omits the regen command then broken"""
    stale = _write(tmp_path / "data_classes_ignored.json", "[\n]\n")
    monkeypatch.setattr(data_class_guard, "IGNORED_ARTIFACT", stale)
    assert data_class_guard.check({"tracks"}) == 1
    out = capsys.readouterr().out
    assert REGEN in out
    assert "data_classes_ignored.json" in out


def test_a_reformatted_ignored_mirror_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """if the same rows in a different json layout pass then broken"""
    rows = json.loads(IGNORED_ARTIFACT.read_text(encoding="utf-8"))
    reformatted = _write(tmp_path / "data_classes_ignored.json", json.dumps(rows, indent=2) + "\n")
    monkeypatch.setattr(data_class_guard, "IGNORED_ARTIFACT", reformatted)
    assert data_class_guard.ignored_artifact_fixes()


def test_a_changed_gitignore_is_caught_not_just_formatting(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """if a .gitignore edit without a regen passes, or a regenerated mirror fails, then broken"""
    gitignore = _write(tmp_path / ".gitignore", TINY_GITIGNORE)
    monkeypatch.setattr(data_class_guard, "GITIGNORE_PATH", gitignore)
    assert data_class_guard.ignored_artifact_fixes()
    regenerated = render_ignored_artifact(parse_gitignore(TINY_GITIGNORE))
    monkeypatch.setattr(data_class_guard, "IGNORED_ARTIFACT", _write(tmp_path / "mirror.json", regenerated))
    assert data_class_guard.ignored_artifact_fixes() == []


def test_matching_mirror_and_doc_pass() -> None:
    """if the committed mirror and doc, both in sync, make the guard exit 1 then broken"""
    assert data_class_guard.ignored_artifact_fixes() == []
    assert data_class_guard.check({"tracks"}) == 0
