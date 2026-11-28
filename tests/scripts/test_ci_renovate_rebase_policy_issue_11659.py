"""Issue #11659: merge-queue assertions do not belong in the renovate rebase policy suite.

- [if] merge-queue assertions return to renovate rebase policy [then] fail issue #11659, [else stop].
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

pytestmark = pytest.mark.requirement("INFRA-03")

POLICY_MODULE = Path(__file__).with_name("test_ci_renovate_rebase_policy.py")
_REMOVED_TEST = "test_renovate_prs_land_through_the_merge_queue"


def _policy_test_names() -> set[str]:
    tree = ast.parse(POLICY_MODULE.read_text(encoding="utf-8"))
    return {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")}


def test_merge_queue_renovate_test_is_absent_from_rebase_policy_module() -> None:
    """[if] merge-queue test still exists in rebase policy file [then] issue #11659 is unmet, [else stop]."""
    assert _REMOVED_TEST not in _policy_test_names()


def test_rebase_policy_module_does_not_assert_trunk_merge_queue_submitters() -> None:
    """[if] rebase policy still asserts renovate bot submitters [then] issue #11659 is unmet, [else stop]."""
    source = POLICY_MODULE.read_text(encoding="utf-8")
    assert "allowedBotSubmitters" not in source
    assert "renovate[bot]" not in source
    assert "trunk-merge-queue.json" not in source


def test_rebase_schedule_policy_tests_still_present_and_pass() -> None:
    """[if] nested rebase or schedule tests were deleted [then] renovate policy regressed, [else stop]."""
    expected = {
        "test_renovate_rebases_only_on_conflict",
        "test_no_rule_or_preset_brings_base_move_rebases_back",
        "test_existing_renovate_branches_update_only_inside_the_schedule",
    }
    assert expected <= _policy_test_names()
    mod = importlib.import_module("tests.scripts.test_ci_renovate_rebase_policy")
    for name in expected:
        getattr(mod, name)()
