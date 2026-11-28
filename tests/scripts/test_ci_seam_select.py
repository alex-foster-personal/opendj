"""Module-level pytest selection for webui-only change sets (SMARTEST-CI round 14/15).

`scripts/ci_seam_select.py` decides which pytest modules a webui-only diff can break. The
fixture repository below is a real git repository with one module per edge kind, so every
assertion is about the production reader over real files. Nothing is mocked.

Regression lines:
  - if a test importing a module that mentions the frontend is not selected then broken
  - if a test reaching it through a `tests.` helper, an imported module's parent
    `__init__`, its own ancestor package `__init__`, or a conftest is not selected then
    broken (round 12's estimate missed import/conftest edges; round 15 adds own-ancestor)
  - if a test with no path to the frontend is selected then broken (overshoot: the
    selection would be the suite)
  - if a docstring-only mention selects anything then broken
  - if an identifier-shaped key literal (`frontend_port`) selects anything then broken,
    while a prose literal ("build the frontend first") still selects
  - if a python, infra, engine or queue-draft diff narrows then broken
  - if an unparseable file or a reader that finds no mention narrows anything then broken
  - if the real tree's selection drops engine_core's tests then broken (they reach the
    frontend through apps/engine_core/app.py)
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import ci_plan
from scripts.ci_plan_sources import PlanError, is_test_module
from scripts.ci_seam_select import (
    Selection,
    _durations,
    frontend_consumers,
    select_tests,
    selected_share,
    tracked_python_files,
)

REPO = Path(__file__).resolve().parents[2]
WEBUI_CHANGE = ["apps/webui/frontend/src/lib/components/rb/Deck.svelte"]

FIXTURE_FILES: dict[str, str] = {
    "apps/__init__.py": "",
    "apps/web/__init__.py": "",
    "apps/web/serve.py": 'DIST = "apps/webui/frontend/dist"\n',
    "apps/pkg/__init__.py": 'BUILD = "frontend"\n',
    "apps/pkg/sub.py": "X = 1\n",
    "apps/other/__init__.py": "",
    "apps/other/x.py": "Y = 2\n",
    "apps/other/doc.py": '"""Mentions the frontend in a docstring only."""\nZ = 3\n',
    "apps/other/keys.py": 'ALLOWED = ("backend_port", "frontend_port")\n',
    "apps/web/hint.py": 'HINT = "build the frontend first"\n',
    "tests/__init__.py": "",
    "tests/web/__init__.py": "",
    "tests/web/_helper.py": "from apps.web.serve import DIST\n",
    "tests/web/test_serve.py": "from apps.web import serve\n",
    "tests/misc/__init__.py": "",
    "tests/misc/test_via_helper.py": "from tests.web._helper import DIST\n",
    "tests/misc/test_via_init.py": "from apps.pkg.sub import X\n",
    "tests/conf/__init__.py": "",
    "tests/conf/conftest.py": "from apps.web.serve import DIST\n",
    "tests/conf/test_plain.py": "def test_x():\n    pass\n",
    "tests/conf/sub/test_deep.py": "def test_y():\n    pass\n",
    "tests/pkg/__init__.py": 'TAG = "frontend"\n',
    "tests/pkg/test_plain.py": "def test_plain():\n    pass\n",
    "tests/unrelated/__init__.py": "",
    "tests/unrelated/test_x.py": "from apps.other.x import Y\n",
    "tests/unrelated/test_doc.py": "from apps.other.doc import Z\n",
    "tests/unrelated/test_keys.py": "from apps.other.keys import ALLOWED\n",
    "tests/web/test_hint.py": "from apps.web.hint import HINT\n",
    "tests/always/test_a.py": "def test_a():\n    pass\n",
    # Sol P2 on #4677: pytest runs a test package's __init__ when it collects a module in it.
    "tests/initpkg/__init__.py": "from apps.web.serve import DIST\n",
    "tests/initpkg/test_plain.py": "def test_z():\n    pass\n",
    "apps/shared/telemetry/scrub.py": 'REDACT = ["frontend_port"]\n',
}
EXPECTED = {
    "tests/web/test_serve.py",
    "tests/web/test_hint.py",
    "tests/misc/test_via_helper.py",
    "tests/misc/test_via_init.py",
    "tests/conf/test_plain.py",
    "tests/conf/sub/test_deep.py",
    "tests/pkg/test_plain.py",
    "tests/always/test_a.py",
    "tests/initpkg/test_plain.py",
}
NEVER = {"tests/unrelated/test_x.py", "tests/unrelated/test_doc.py", "tests/unrelated/test_keys.py"}


def _config(full_triggers: tuple[str, ...] = ()) -> ci_plan.Config:
    frontend = ci_plan.Scope(
        name="webui_frontend",
        sources=("apps/webui/frontend/",),
        tests=(),
        mentions=("apps/webui/frontend", "frontend"),
    )
    return ci_plan.Config(full_triggers=full_triggers, always=("tests/always/",), scopes=(frontend,))


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    for relative, text in files.items():
        (repo / relative).parent.mkdir(parents=True, exist_ok=True)
        (repo / relative).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    return repo


@pytest.fixture
def fixture_repo(tmp_path: Path) -> Path:
    return _repo(tmp_path, FIXTURE_FILES)


# ----- the edges ------------------------------------------------------------------


def test_a_webui_only_diff_selects_every_consumer_and_nothing_else(fixture_repo: Path) -> None:
    selection = select_tests(fixture_repo, _config(), "pull_request", "af--x", WEBUI_CHANGE)
    assert selection.full is False, selection.reason
    assert selection.test_modules == EXPECTED, selection.test_modules ^ EXPECTED


@pytest.mark.parametrize("module", sorted(NEVER))
def test_a_module_with_no_path_to_the_frontend_is_not_selected(fixture_repo: Path, module: str) -> None:
    """Overshoot control: unrelated package tests stay out even though they live under
    `tests/unrelated/__init__.py` (that initializer does not reach the frontend)."""
    selection = select_tests(fixture_repo, _config(), "pull_request", "af--x", WEBUI_CHANGE)
    assert module not in selection.test_modules


def test_own_ancestor_package_init_selects_plain_test_module(fixture_repo: Path) -> None:
    """#4774: pytest runs tests/pkg/__init__.py before collecting test_plain."""
    frontend_consumers.cache_clear()
    consumers = frontend_consumers(fixture_repo, ("frontend",))
    assert "tests/pkg/__init__.py" in consumers
    assert "tests/pkg/test_plain.py" in consumers


def test_frontend_port_literal_does_not_seed_the_consumer_graph(fixture_repo: Path) -> None:
    """#13278: allowlist keys like ``frontend_port`` must not match bare ``frontend``."""
    frontend_consumers.cache_clear()
    consumers = frontend_consumers(fixture_repo, ("frontend",))
    assert "apps/shared/telemetry/scrub.py" not in consumers


def test_untracked_files_never_enter_the_graph(fixture_repo: Path) -> None:
    """A `.venv` or scratch file is not a consumer: only `git ls-files` is read."""
    stray = fixture_repo / ".venv/lib/test_stray.py"
    stray.parent.mkdir(parents=True)
    stray.write_text('P = "frontend"\n', encoding="utf-8")
    frontend_consumers.cache_clear()
    consumers = frontend_consumers(fixture_repo, ("frontend",))
    assert not any(path.startswith(".venv/") for path in consumers)


# ----- what never narrows ---------------------------------------------------------


@pytest.mark.parametrize(
    ("event", "head_ref", "files", "config"),
    [
        ("pull_request", "af--x", ["apps/web/serve.py"], _config()),
        ("pull_request", "af--x", [*WEBUI_CHANGE, "apps/other/x.py"], _config()),
        ("pull_request", "af--x", [*WEBUI_CHANGE, ".github/workflows/ci.yml"], _config()),
        ("pull_request", "af--x", ["apps/audio-engine/src/main.rs"], _config()),
        ("pull_request", "trunk-merge/main/1", WEBUI_CHANGE, _config()),
        ("push", "", WEBUI_CHANGE, _config()),
        ("pull_request", "af--x", WEBUI_CHANGE, _config(full_triggers=("apps/webui/frontend/**",))),
    ],
)
def test_every_non_webui_only_case_is_full(
    fixture_repo: Path, event: str, head_ref: str, files: list[str], config: ci_plan.Config
) -> None:
    selection = select_tests(fixture_repo, config, event, head_ref, files)
    assert selection.full is True, selection.reason


def test_an_unparseable_python_file_raises_rather_than_narrowing(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {**FIXTURE_FILES, "tests/web/test_broken.py": "def (:\n"})
    frontend_consumers.cache_clear()
    with pytest.raises(PlanError, match="test_broken"):
        select_tests(repo, _config(), "pull_request", "af--x", WEBUI_CHANGE)


def test_a_reader_that_finds_no_mention_raises(tmp_path: Path) -> None:
    """Zero seeds is the reader's error signature, never an empty selection."""
    repo = _repo(tmp_path, {"apps/__init__.py": "", "tests/test_a.py": "X = 1\n"})
    frontend_consumers.cache_clear()
    with pytest.raises(PlanError, match="no tracked Python file mentions"):
        select_tests(repo, _config(), "pull_request", "af--x", WEBUI_CHANGE)


# ----- share ----------------------------------------------------------------------


def test_selected_share_counts_only_selected_modules() -> None:
    durations = {"tests/a.py::t1": 30.0, "tests/a.py::t2": 10.0, "tests/b.py::t": 60.0}
    selection = Selection(False, frozenset({"tests/a.py"}), "x")
    assert selected_share(selection, durations) == pytest.approx(0.4)
    assert selected_share(Selection(True, frozenset(), "x"), durations) == 1.0
    with pytest.raises(PlanError, match="records no time"):
        selected_share(selection, {})


# ----- the real tree --------------------------------------------------------------


def test_the_real_tree_selects_engine_cores_tests_for_a_webui_only_diff() -> None:
    """Shipped-data control: tests/engine_core reaches the frontend through
    apps/engine_core/app.py, which serves the build. Round 12 named this edge.

    Overshoot: webui-only shadow must not approach the whole suite (#13278 fixes
    ``frontend_port`` false seed matching in ``frontend_consumers``)."""
    frontend_consumers.cache_clear()
    selection = select_tests(REPO, ci_plan.read_config(), "pull_request", "af--x", WEBUI_CHANGE)
    assert selection.full is False, selection.reason
    engine_core = {m for m in selection.test_modules if m.startswith("tests/engine_core/")}
    assert engine_core, "no tests/engine_core module selected: the closure is broken"
    all_tests = frozenset(p for p in tracked_python_files(REPO) if is_test_module(p))
    assert selection.test_modules <= all_tests
    selected = len(selection.test_modules)
    assert selected < 0.9 * len(all_tests), "the selection is (nearly) the whole suite: overshoot"
    share = selected_share(selection, _durations(REPO))
    assert share < 0.9, f"the duration share is (nearly) 1.0: overshoot ({share:.4f})"


def test_the_shadow_cli_logs_a_full_selection_for_a_push(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "scripts.ci_seam_select", "shadow"],
        cwd=REPO,
        env={**os.environ, "GITHUB_EVENT_NAME": "push"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert '"full": true' in result.stdout
    assert '"share": 1.0' in result.stdout
