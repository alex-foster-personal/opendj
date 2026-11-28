"""skill_tree_lint extensionless local path query/fragment stripping (issue #11640)."""

from __future__ import annotations

from pathlib import Path

from tests.scripts.skill_tree_lint_support import _repo, _skill, measure


def test_extensionless_fragment_on_a_local_token_is_not_a_handoff(tmp_path: Path) -> None:
    """[if] a skill doc contains guide#skill:target-skill [then] depth stays 0, [else stop]."""
    repo = _repo(tmp_path)
    _skill(repo, "target-skill", "Does the work.")
    _skill(repo, "docs-skill", "See guide#skill:target-skill for it.")
    assert measure(repo).skill_ref_depth_max == 0


def test_extensionless_query_on_a_local_token_is_not_a_handoff(tmp_path: Path) -> None:
    """[if] a skill doc contains guide?next=skills/target-skill [then] depth stays 0, [else stop]."""
    repo = _repo(tmp_path)
    _skill(repo, "target-skill", "Does the work.")
    _skill(repo, "docs-skill", "See guide?next=skills/target-skill for it.")
    assert measure(repo).skill_ref_depth_max == 0


def test_bare_skill_invocation_after_suffix_strip_still_handoffs(tmp_path: Path) -> None:
    """[if] bare skill:target-skill remains in prose [then] depth is 1, [else stop]."""
    repo = _repo(tmp_path)
    _skill(repo, "target-skill", "Does the work.")
    _skill(repo, "docs-skill", "Then run skill:target-skill.")
    assert measure(repo).skill_ref_depth_max == 1


def test_fragment_stripped_so_skills_ratchet_does_not_false_alarm(tmp_path: Path) -> None:
    """[if] fragment stayed on extensionless token [then] ratchet would count a handoff, [else stop]."""
    repo = _repo(tmp_path)
    _skill(repo, "target-skill", "Does the work.")
    _skill(repo, "docs-skill", "Read guide#skill:target-skill then notes?next=skills/target-skill.")
    report = measure(repo)
    assert report.skill_ref_depth_max == 0
    assert report.cyclic_skill_refs == 0
