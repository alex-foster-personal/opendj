"""A PR head runs the derived-block guards exactly when its diff moves their inputs (issue #11975).

[if] a PR moves a derived block's inputs without regenerating it [then] that PR's own head runs the guard and fails, [else stop].

Regression lines:
  - if a test that adds an import of another scope does not pin the dependents guard then broken
  - if a closure module that adds an import does not pin the helper_carried_paths guard then broken
  - if a body-only edit pins any derived guard then broken
  - if a same-scope import in a scope source pins the dependents guard then broken
  - if an import whose dependents edge is already committed pins the dependents guard then broken
  - if a new test module that lists the tree does not pin the index-reader guard then broken
  - if a file the readers cannot parse pins nothing then broken
  - if the real diff base read misses a changed import then broken
  - if a route module the engine app imports does not rank the openapi guard at distance 0 then broken
  - if a caller's derived pin ranks behind distance 0 then broken
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.affected_tests import REPO
from scripts.ci_derived_inputs import (
    CARRY_PATHS,
    DEPENDENTS,
    INDEX_READERS,
    DerivedGuard,
    derived_guards_for,
    pinned_derived_guards,
)
from scripts.ci_plan import Config, Scope
from scripts.ci_test_selection_rules import (
    INPUT_PINNED_DISTANCE,
    OPENAPI_CURRENCY_GUARD,
    OPENAPI_REACH_REASON,
    Graph,
    select_tests,
)

pytestmark = pytest.mark.requirement("OPS-16")


def _config(b_dependents: tuple[str, ...] = ()) -> Config:
    return Config(
        (),
        ("tests/*.py", "tests/support/"),
        (
            Scope("a", ("apps/a/",), ("tests/a/",)),
            Scope("b", ("apps/b/",), ("tests/b/",), dependents=b_dependents),
            Scope("c", ("apps/c/",), ("tests/c/",)),
        ),
        helper_carried=("c",),
        helper_carried_paths=("apps/c/used.py",),
    )


def _tree(tmp_path: Path) -> Path:
    for package in ("apps/a", "apps/b", "apps/c", "scripts", "tests"):
        (tmp_path / package).mkdir(parents=True, exist_ok=True)
    return tmp_path


def _moved(
    tmp_path: Path, before: dict[str, str | None], after: dict[str, str | None], config: Config | None = None
) -> set[DerivedGuard]:
    root = _tree(tmp_path)
    changed = sorted(set(before) | set(after))
    return set(derived_guards_for(changed, before.get, after.get, config or _config(), root))


def test_a_test_that_starts_importing_another_scope_pins_the_dependents_guard(tmp_path: Path) -> None:
    """[if] a test adds an import of another scope's sources [then] the dependents guard runs on that head, [else stop]."""
    path = "tests/a/test_x.py"
    moved = _moved(tmp_path, {path: "import apps.a.m\n"}, {path: "import apps.a.m\nimport apps.b.n\n"})
    assert moved == {DEPENDENTS}


def test_an_import_whose_edge_is_already_committed_pins_nothing(tmp_path: Path) -> None:
    """[if] a test imports a scope its own scope already depends on [then] no block moves and no guard runs, [else stop]."""
    path = "tests/a/test_x.py"
    moved = _moved(tmp_path, {path: None}, {path: "import apps.b.n\n"}, _config(b_dependents=("a",)))
    assert moved == set()


def test_a_new_test_of_its_own_scope_pins_nothing(tmp_path: Path) -> None:
    """[if] a new test imports only its own scope, which reaches no other [then] no edge appears, [else stop]."""
    path = "tests/a/test_new.py"
    assert _moved(tmp_path, {path: None}, {path: "import apps.a.m\n\ndef test(): pass\n"}) == set()


def test_a_closure_module_that_adds_an_import_pins_the_carry_guard(tmp_path: Path) -> None:
    """[if] a module in the committed closure adds a same-scope import [then] the carry guard runs, and dependents do not, [else stop].

    The 18:42Z Tue 10 Nov shape: a closure file started importing a carried module the list lacked."""
    path = "apps/c/used.py"
    moved = _moved(tmp_path, {path: "x = 1\n"}, {path: "from apps.c import other\nx = 1\n"})
    assert moved == {CARRY_PATHS}


def test_a_body_only_edit_pins_nothing(tmp_path: Path) -> None:
    """[if] a change edits code without touching imports, mentions or loads [then] no derived guard is added, [else stop]."""
    moved = _moved(
        tmp_path,
        {"apps/c/used.py": "import apps.a.m\nx = 1\n", "tests/a/test_x.py": "import apps.b.n\n\ndef test(): pass\n"},
        {
            "apps/c/used.py": "import apps.a.m\nx = 2\n",
            "tests/a/test_x.py": "import apps.b.n\n\ndef test(): assert 1\n",
        },
    )
    assert moved == set()


def test_a_same_scope_import_outside_the_closure_pins_nothing(tmp_path: Path) -> None:
    """[if] a scope source outside the closure imports its own scope [then] neither scope guard runs, [else stop]."""
    path = "apps/a/m.py"
    assert _moved(tmp_path, {path: "x = 1\n"}, {path: "from apps.a import other\n"}) == set()


def test_a_cross_scope_import_in_a_source_pins_the_dependents_guard(tmp_path: Path) -> None:
    """[if] a scope source starts importing another scope [then] the reachability moves and dependents run, [else stop]."""
    path = "apps/a/m.py"
    assert _moved(tmp_path, {path: "x = 1\n"}, {path: "from apps.b import n\n"}) == {DEPENDENTS}


def test_a_new_test_module_that_lists_the_tree_pins_the_index_reader_guard(tmp_path: Path) -> None:
    """[if] a new test module spells `git ls-files` [then] the index-reader guard runs, [else stop]."""
    path = "tests/a/test_new.py"
    text = 'import subprocess\nsubprocess.run(["git", "ls-files"])\n'
    assert INDEX_READERS in _moved(tmp_path, {path: None}, {path: text})


def test_a_new_file_in_a_carried_scope_pins_the_carry_guard(tmp_path: Path) -> None:
    """[if] a file is added under a carried scope [then] an import that resolved to nothing may now reach it, [else stop]."""
    path = "apps/c/fresh.py"
    assert CARRY_PATHS in _moved(tmp_path, {path: None}, {path: "x = 1\n"})


def test_a_scope_config_edit_pins_both_scope_guards(tmp_path: Path) -> None:
    """[if] ci/test-scopes.yml changes [then] both of its derived blocks are checked, [else stop]."""
    moved = _moved(tmp_path, {"ci/test-scopes.yml": "a"}, {"ci/test-scopes.yml": "b"})
    assert moved == {DEPENDENTS, CARRY_PATHS}


def test_a_file_that_does_not_parse_pins_every_guard(tmp_path: Path) -> None:
    """[if] a changed file cannot be read [then] every derived guard runs rather than none, [else stop]."""
    path = "tests/a/test_x.py"
    assert _moved(tmp_path, {path: "x = 1\n"}, {path: "def (:\n"}) == {DEPENDENTS, CARRY_PATHS, INDEX_READERS}


def test_the_git_base_read_sees_an_added_import(tmp_path: Path) -> None:
    """[if] the real reader compares a commit with the checkout [then] an import added since the base pins its guard, [else stop]."""
    root = _tree(tmp_path)
    (root / "ci").mkdir()
    (root / "ci" / "test-scopes.yml").write_text(
        "version: 3\nfull_triggers: []\nalways: []\nhelper_carried: []\nhelper_carried_paths: []\n"
        'scopes:\n  - name: a\n    sources: ["apps/a/"]\n    tests: ["tests/a/"]\n'
        '  - name: b\n    sources: ["apps/b/"]\n    tests: ["tests/b/"]\n',
        encoding="utf-8",
    )
    test = root / "tests" / "a" / "test_x.py"
    test.parent.mkdir()
    test.write_text("import apps.a.m\n", encoding="utf-8")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q"], cwd=root, check=True)
    subprocess.run([*git, "add", "-A"], cwd=root, check=True)
    subprocess.run([*git, "commit", "-qm", "base"], cwd=root, check=True)
    test.write_text("import apps.a.m\nimport apps.b.n\n", encoding="utf-8")
    pins = pinned_derived_guards(root, ["tests/a/test_x.py", "tests/a/test_gone.py"], "HEAD")
    assert [module for module, _ in pins] == [DEPENDENTS.module]
    assert "tests/a/test_x.py" in pins[0][1]


def test_every_guard_names_a_regenerate_command() -> None:
    """[if] a derived guard has no fix to print [then] a red head says what broke but not how to mend it, [else stop]."""
    for guard in (DEPENDENTS, CARRY_PATHS, INDEX_READERS):
        assert guard.regenerate and Path(guard.module).is_file(), guard


# ----- the selector ranks what the diff feeds at distance 0 -----

#: #11727's culprit (SETREC-08, 88cac105a4): a route model added in apps/sets/api.py, outside the
#: openapi currency guard's path prefixes, merged green and left main red at 06:19Z Tue 10 Nov 2026.
PR_SETREC_08_ROUTE = "apps/sets/api.py"


@pytest.fixture(scope="module")
def graph() -> Graph:
    return Graph.load(REPO)


def test_a_route_the_engine_app_imports_ranks_the_openapi_guard_with_the_change(graph: Graph) -> None:
    """[if] #11727's culprit route ranks the openapi guard behind distance 0 [then] the cap drops it, so fail, [else stop]."""
    selection = select_tests([PR_SETREC_08_ROUTE], [], REPO, graph=graph)
    assert selection.distance[OPENAPI_CURRENCY_GUARD] == INPUT_PINNED_DISTANCE == 0
    assert OPENAPI_REACH_REASON in selection.reasons[OPENAPI_CURRENCY_GUARD]


def test_a_change_the_engine_app_does_not_import_leaves_the_openapi_guard_unpinned(graph: Graph) -> None:
    """[if] a pre-push tooling change pins the openapi guard [then] the reach rule is unscoped, so fail, [else stop]."""
    selection = select_tests(["scripts/pre_push_guards.py"], [], REPO, graph=graph)
    assert OPENAPI_REACH_REASON not in selection.reasons.get(OPENAPI_CURRENCY_GUARD, [])


def test_a_caller_pin_ranks_its_guard_at_distance_zero(graph: Graph) -> None:
    """[if] a derived-block pin ranks behind the change [then] the cap can still cut the guard, so fail, [else stop]."""
    reason = "derived-block guard (test)"
    selection = select_tests([PR_SETREC_08_ROUTE], [], REPO, graph=graph, pinned=((DEPENDENTS.module, reason),))
    assert selection.distance[DEPENDENTS.module] == 0
    assert reason in selection.reasons[DEPENDENTS.module]
