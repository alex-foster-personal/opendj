"""Windows delimited paths in skill handoff prose (issue #11638).

Sibling of ``test_skill_tree_lint.py`` for ``scripts/skill_tree_lint.py``.
"""

from __future__ import annotations

from pathlib import Path

from scripts.skill_tree_lint import measure
from scripts.skill_tree_lint_markdown import _code_path

from tests.scripts.skill_tree_lint_support import _repo, _skill


def test_quoted_windows_drive_path_with_spaces_is_not_a_handoff(tmp_path: Path) -> None:
    """[if] a skill doc quotes a spaced Windows drive path under skills/ [then] depth stays 0, [else stop]."""
    repo = _repo(tmp_path)
    _skill(repo, "target-skill", "Does the work.")
    body = r'Install from "C:\Program Files\skills\target-skill\SKILL.md" on the PC.'
    _skill(repo, "docs-skill", body)
    assert measure(repo).skill_ref_depth_max == 0


def test_unc_windows_path_in_code_span_is_not_a_handoff(tmp_path: Path) -> None:
    """[if] a skill doc code-spans a UNC path under skills/ [then] depth stays 0, [else stop]."""
    repo = _repo(tmp_path)
    _skill(repo, "target-skill", "Does the work.")
    body = r"Copy `\\server\share\skills\target-skill\SKILL.md` to the laptop."
    _skill(repo, "docs-skill", body)
    assert measure(repo).skill_ref_depth_max == 0


def test_skill_invocation_beside_unrelated_windows_path_still_counts(tmp_path: Path) -> None:
    """[if] skill:target-skill sits beside a Windows path with no skills/ segment [then] depth is 1, [else stop]."""
    repo = _repo(tmp_path)
    _skill(repo, "target-skill", "Does the work.")
    body = r"Open `D:\iCloudDrive\notes.md` then run skill:target-skill."
    _skill(repo, "docs-skill", body)
    assert measure(repo).skill_ref_depth_max == 1


def test_code_path_classifies_spaced_windows_paths_before_name_matching(tmp_path: Path) -> None:
    """[if] _code_path sees a delimited spaced Windows path [then] it is a path not prose, [else stop]."""
    sample = r"C:\Program Files\skills\target-skill\SKILL.md"
    assert _code_path(sample)
    assert _code_path(r"\\server\share\skills\target-skill\SKILL.md")
