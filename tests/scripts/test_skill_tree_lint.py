"""Tests for scripts/skill_tree_lint.py, each measurement proven in both directions.

Every fixture is a real directory of real markdown built in tmp_path and read
through the production scanner. A measurement that only ever reports its happy
value is not a measurement, so each one gets a case that must move it and a
control that must leave it alone.

Split into sibling modules in this directory:
``test_skill_tree_lint_file_refs.py``, ``test_skill_tree_lint_skill_graph.py``,
``test_skill_tree_lint_remote_destinations.py``, ``test_skill_tree_lint_windows_paths.py``, and
``test_skill_tree_lint_cycles_rules_gate.py``. Shared helpers live in
``skill_tree_lint_support.py``.
"""

from __future__ import annotations

from pathlib import Path

from scripts.skill_tree_lint import measure

from tests.scripts.skill_tree_lint_support import _repo, _skill


def test_ssh_alias_username_free_scp_is_remote_not_a_handoff(tmp_path: Path) -> None:
    """[if] work_host:org/skills/target-skill/SKILL.md is in prose [then] depth stays 0, [else stop]."""
    repo = _repo(tmp_path)
    _skill(repo, "target-skill", "Does the work.")
    _skill(
        repo,
        "docs-skill",
        "Clone work_host:org/skills/target-skill/SKILL.md first.",
    )
    assert measure(repo).skill_ref_depth_max == 0


def test_step_two_colon_skills_is_a_local_handoff(tmp_path: Path) -> None:
    """[if] Step 2:skills/x stays prose [then] it names target-skill locally, [else stop]."""
    repo = _repo(tmp_path)
    _skill(repo, "target-skill", "Does the work.")
    _skill(repo, "docs-skill", "Step 2:skills/target-skill next.")
    assert measure(repo).skill_ref_depth_max == 1


def test_three_octet_dotted_form_colon_skills_is_a_local_handoff(tmp_path: Path) -> None:
    """[if] 1.2.3:skills/x stays prose [then] it names target-skill locally, [else stop]."""
    repo = _repo(tmp_path)
    _skill(repo, "target-skill", "Does the work.")
    _skill(repo, "docs-skill", "See 1.2.3:skills/target-skill next.")
    assert measure(repo).skill_ref_depth_max == 1


def test_ssh_alias_scp_token_is_stripped_from_skill_prose(tmp_path: Path) -> None:
    """[if] SSH-alias SCP stays in prose [then] the ratchet sees a false handoff, [else stop]."""
    repo = _repo(tmp_path)
    _skill(repo, "target-skill", "Does the work.")
    _skill(repo, "docs-skill", "Clone work_host:org/skills/target-skill/SKILL.md first.")
    assert measure(repo).skill_ref_depth_max == 0
