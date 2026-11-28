"""Round 23: a DEPENDENT scope contributes only the test modules that can reach the change.

A scope is a dependent of another when ANY of its test modules imports it, and the planner then ran
ALL of its test modules: a change to two `scripts/` modules ran 1330 test modules, of which
narrowing keeps 532 (the built replay). `narrow` keeps the changed scopes' tests and the
always-run tests whole and, from a dependent scope, the modules whose static reach (their imports,
their conftest chain's, and the repository modules their literals name, closed transitively)
holds a changed `.py` file, or spells a mention of a changed non-Python file.

[if] a test module that can reach a changed file is left out of a narrowed plan [then] fail here, [else stop].

Reach-index cases live in ``test_ci_plan_narrow_reach_*.py``; shared helpers in
``test_ci_plan_narrow_support.py``. This file keeps the narrow pure cases only.
The sibling modules plus this entry are listed in ``ci/pr-always-run.txt`` so the
whole-tree guard set still runs the full 139-case suite without duplicate collection.
"""

from __future__ import annotations

import pytest

from scripts.ci_plan import Change, Config, Plan, Scope, Verdict, plan
from scripts.ci_plan_narrow import Reach, narrow
from tests.scripts.test_ci_plan_narrow_support import CONFIG, MODULES, _narrowed, _reach

pytestmark = pytest.mark.requirement("OPS-16")


def test_a_dependent_module_that_cannot_reach_the_change_is_dropped() -> None:
    index = _reach(test_uses_core=Reach(frozenset({"apps/core/model.py"}), frozenset(), frozenset()))
    got = _narrowed(("apps/core/model.py",), index)
    assert got.verdict is Verdict.SCOPED, got.reason
    assert "tests/web/test_uses_core.py" in got.test_paths
    assert "tests/web/test_unrelated.py" not in got.test_paths
    assert "tests/web/" not in got.test_paths


def test_the_changed_scopes_tests_and_the_always_run_tests_stay_whole() -> None:
    got = _narrowed(("apps/core/model.py",), _reach())
    assert "tests/core/" in got.test_paths
    assert "tests/*.py" in got.test_paths


def test_a_dependent_scope_no_module_of_which_reaches_the_change_contributes_nothing() -> None:
    got = _narrowed(("apps/core/model.py",), _reach())
    assert not [p for p in got.test_paths if p.startswith(("tests/web/", "tests/raw/"))], got.test_paths
    assert got.scopes == ("core",), "a dependent that contributes no test is not a selected scope"


def test_a_module_whose_reach_cannot_be_read_is_kept() -> None:
    index: dict[str, Reach | None] = dict(_reach())
    index["tests/web/test_unrelated.py"] = None
    got = _narrowed(("apps/core/model.py",), index)
    assert "tests/web/test_unrelated.py" in got.test_paths


def test_a_module_missing_from_the_index_is_kept() -> None:
    """The universe is passed in, so a module the index never read is kept, never forgotten."""
    index: dict[str, Reach | None] = dict(_reach())
    del index["tests/raw/test_raw.py"]
    got = _narrowed(("apps/core/model.py",), index)
    assert "tests/raw/test_raw.py" in got.test_paths


@pytest.mark.parametrize("walked", ["apps", "apps/core", "."])
def test_a_module_that_walks_a_directory_holding_the_change_is_kept(walked: str) -> None:
    """A scanner names the directory it walks, never the file: `REPO / "apps"` then `rglob("*.py")`
    reads every file below it (`tests/quality/test_underscored_param_callers.py`, Codex on #7495)."""
    index = _reach(test_unrelated=Reach(frozenset({"tests/web/test_unrelated.py"}), frozenset(), frozenset({walked})))
    got = _narrowed(("apps/core/model.py",), index)
    assert "tests/web/test_unrelated.py" in got.test_paths


def test_a_walked_directory_that_does_not_hold_the_change_keeps_nothing() -> None:
    index = _reach(
        test_unrelated=Reach(frozenset({"tests/web/test_unrelated.py"}), frozenset({"apps"}), frozenset({"apps/web"}))
    )
    got = _narrowed(("apps/core/model.py",), index)
    assert "tests/web/test_unrelated.py" not in got.test_paths, "a spelled directory that is not walked keeps nothing"


def test_a_non_python_change_keeps_the_dependent_modules_that_spell_its_mention() -> None:
    index = _reach(
        test_reads_docs=Reach(frozenset({"tests/web/test_reads_docs.py"}), frozenset({"docs/guide.md"}), frozenset())
    )
    got = _narrowed(("docs/guide.md",), index)
    assert "tests/web/test_reads_docs.py" in got.test_paths
    assert "tests/web/test_unrelated.py" not in got.test_paths


def test_a_non_python_change_with_no_matching_mention_keeps_its_dependents_whole() -> None:
    """`docs` declares the needle `docs`; a path that does not contain it was claimed by a source
    prefix alone, so no module-level reading can find its readers."""
    config = Config(
        CONFIG.full_triggers,
        CONFIG.always,
        (*CONFIG.scopes[:2], Scope("docs", ("handbook/",), (), ("web",), mentions=("docs",)), *CONFIG.scopes[3:]),
    )
    changes = (Change("M", "handbook/guide.md"),)
    got = narrow(plan(changes, config), changes, config, MODULES, _reach(), frozenset())
    assert "tests/web/" in got.test_paths


def test_a_full_plan_is_returned_unchanged() -> None:
    config = Config(("pyproject.toml",), CONFIG.always, CONFIG.scopes)
    changes = (Change("M", "pyproject.toml"),)
    before = plan(changes, config)
    assert narrow(before, changes, config, MODULES, _reach(), frozenset()) == before


def test_a_whole_tree_guard_is_never_narrowed_away() -> None:
    """`ci/pr-always-run.txt` lists the guards that scan every tracked file without spelling one
    (the OSS audit, the DDL authority scan), so no reach can show they read the change (Codex on #7495)."""
    got = _narrowed(("docs/guide.md",), _reach(), guards=frozenset({"tests/web/test_unrelated.py"}))
    assert "tests/web/test_unrelated.py" in got.test_paths
    assert "tests/web/test_uses_core.py" not in got.test_paths


def test_a_module_that_runs_code_of_the_changed_data_files_scope_is_kept() -> None:
    """`Path(__file__).parent / "data.json"` spells no needle, so code of the scope that owns a changed
    non-Python file may read it unseen: data reads stay scope-granular, as in round 22 (Sentry on #7495)."""
    index = _reach(test_unrelated=Reach(frozenset({"docs/build.py"}), frozenset({"data.json"}), frozenset()))
    got = _narrowed(("docs/data.json",), index)
    assert "tests/web/test_unrelated.py" in got.test_paths
    assert "tests/web/test_uses_core.py" not in got.test_paths


def test_a_module_that_runs_a_test_helper_of_the_changed_data_files_scope_is_kept() -> None:
    """A scope owns its tests too, so a helper under them may read its data unseen (Sol on #7495)."""
    config = Config(
        CONFIG.full_triggers,
        CONFIG.always,
        (Scope("core", ("apps/core/",), ("tests/core/",), ("raw", "web"), mentions=("apps/core",)), *CONFIG.scopes[1:]),
    )
    index = _reach(test_unrelated=Reach(frozenset({"tests/core/rig.py"}), frozenset({"weights.json"}), frozenset()))
    changes = (Change("M", "apps/core/weights.json"),)
    got = narrow(plan(changes, config), changes, config, MODULES, index, frozenset())
    assert "tests/web/test_unrelated.py" in got.test_paths
    assert "tests/web/test_uses_core.py" not in got.test_paths


def test_the_reason_states_the_narrowing() -> None:
    index = _reach(test_uses_core=Reach(frozenset({"apps/core/model.py"}), frozenset(), frozenset()))
    got = _narrowed(("apps/core/model.py",), index)
    assert got.reason.endswith("dependents narrowed to 1 of 4 test modules"), got.reason
