"""Every test that uses a full-app fixture imports it by name (BigRfc-1).

The conftests no longer re-export the full-app fixtures (the activation
switch is deleted), so a test that asks for ``client`` without importing it
fails at setup with "fixture 'client' not found". This guard names the module
and the import to add, and a second guard keeps the conftests themselves off
the app's composition root, which is the whole point of the cut.

Scope: tests/webui (minus tests/webui/analysis, whose conftest defines its own
sandboxed ``client``), tests/engine_core, and tests/opendj_cli (live-engine
fixtures). A module that defines a fixture of the same name itself is exempt,
since its own definition is the one pytest uses.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
APP_FIXTURES = ("client", "insecure_client", "locked_client")
ENGINE_FIXTURES = ("engine", "big_library_engine")
SCOPES = (REPO / "tests" / "webui", REPO / "tests" / "engine_core")
OPENDJ_CLI = REPO / "tests" / "opendj_cli"
OWN_CLIENT = REPO / "tests" / "webui" / "analysis"
CONFTESTS = (
    REPO / "tests" / "webui" / "conftest.py",
    REPO / "tests" / "engine_core" / "conftest.py",
    REPO / "tests" / "opendj_cli" / "conftest.py",
)
APP_ROOT_MODULES = (
    "tests.webui.app_fixtures",
    "tests.opendj_cli.engine_fixtures",
    "apps.webui.server.app",
    "apps.webui.server.app_boot",
    "apps.webui.server.app_shell",
    "apps.webui.server.app_watchers",
    "apps.webui.server.app_wiring",
)


def _asks_for_fixtures(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """A test or a fixture: the functions whose parameters pytest fills by fixture name."""
    if function.name.startswith("test_"):
        return True
    return any("fixture" in ast.unparse(d) for d in function.decorator_list)


def leaning_on_the_reexport(source: str, fixture_names: tuple[str, ...] = APP_FIXTURES) -> list[str]:
    """Fixtures a module's tests and fixtures ask for without importing or defining them."""
    tree = ast.parse(source)
    functions = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]
    defined = {f.name for f in functions}
    imported = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    params = {a.arg for f in functions if _asks_for_fixtures(f) for a in f.args.args + f.args.kwonlyargs}
    return [
        name
        for name in fixture_names
        if name in params and name not in defined and name not in imported and f"{name}_fixture" not in imported
    ]


def _modules() -> list[Path]:
    return sorted(p for scope in SCOPES for p in scope.rglob("test_*.py") if not p.is_relative_to(OWN_CLIENT))


def _opendj_cli_modules() -> list[Path]:
    return sorted(OPENDJ_CLI.glob("test_*.py"))


def test_the_scan_sees_the_suites_it_guards() -> None:
    modules = _modules()
    users = [p for p in modules if "client_fixture" in p.read_text(encoding="utf-8")]
    # Positive control: the scan must reach the modules that build the app.
    # Fewer than this means it is looking in the wrong place, not that all is well.
    assert len(modules) > 200
    assert len(users) > 20
    assert REPO / "tests" / "webui" / "test_playlists.py" in users


def test_a_bare_engine_parameter_is_caught() -> None:
    bare = "def test_x(engine):\n    pass\n"
    imported = "from tests.opendj_cli.engine_fixtures import engine_fixture\n\n" + bare
    fixture = "import pytest\n\n" + "@pytest.fixture\n"
    defined = fixture + "def engine():\n    pass\n\n" + bare
    helper = "def _open(engine):\n    pass\n"
    via_fixture = fixture + "def page(engine):\n    pass\n"
    assert leaning_on_the_reexport(bare, ENGINE_FIXTURES) == ["engine"]
    assert leaning_on_the_reexport(via_fixture, ENGINE_FIXTURES) == ["engine"]
    assert leaning_on_the_reexport(imported, ENGINE_FIXTURES) == []
    assert leaning_on_the_reexport(defined, ENGINE_FIXTURES) == []
    assert leaning_on_the_reexport(helper, ENGINE_FIXTURES) == []


def test_the_opendj_cli_scan_sees_the_suite_it_guards() -> None:
    modules = _opendj_cli_modules()
    users = [p for p in modules if "engine_fixture" in p.read_text(encoding="utf-8")]
    assert len(modules) > 40
    assert len(users) > 5
    assert REPO / "tests" / "opendj_cli" / "test_cli_end_to_end.py" in users


def test_every_live_engine_fixture_user_imports_it_by_name() -> None:
    offenders = {
        str(p.relative_to(REPO)): names
        for p in _opendj_cli_modules()
        if (names := leaning_on_the_reexport(p.read_text(encoding="utf-8"), ENGINE_FIXTURES))
    }
    assert not offenders, (
        "these modules use a live-engine fixture without importing it; add "
        "`from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)`: "
        f"{offenders}"
    )


def test_a_bare_client_parameter_is_caught() -> None:
    bare = "def test_x(client):\n    pass\n"
    imported = "from tests.webui.app_fixtures import client_fixture\n\n" + bare
    fixture = "import pytest\n\n" + "@pytest.fixture\n"
    defined = fixture + "def client():\n    pass\n\n" + bare
    helper = "def _open(client):\n    pass\n"
    via_fixture = fixture + "def page(client):\n    pass\n"
    assert leaning_on_the_reexport(bare) == ["client"]
    assert leaning_on_the_reexport(via_fixture) == ["client"]
    assert leaning_on_the_reexport(imported) == []
    assert leaning_on_the_reexport(defined) == []
    # A plain helper's parameter is not a fixture request.
    assert leaning_on_the_reexport(helper) == []


def test_every_full_app_fixture_user_imports_it_by_name() -> None:
    offenders = {
        str(p.relative_to(REPO)): names
        for p in _modules()
        if (names := leaning_on_the_reexport(p.read_text(encoding="utf-8")))
    }
    assert not offenders, (
        "these modules use a full-app fixture without importing it; add "
        "`from tests.webui.app_fixtures import <name>_fixture  # noqa: F401  (pytest fixtures)`: "
        f"{offenders}"
    )


def imports_of(source: str) -> set[str]:
    """Every module a source file imports, at any depth of the file."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
    return found


def test_the_conftests_stay_off_the_app_root() -> None:
    # Control: the probe sees an app-root import where one exists.
    assert "tests.webui.app_fixtures" in imports_of(
        "from tests.webui.app_fixtures import client_fixture\n"
    )
    assert "apps.webui.server.app" in imports_of("from apps.webui.server.app import create_app\n")
    reached = {
        str(p.relative_to(REPO)): sorted(imports_of(p.read_text(encoding="utf-8")) & set(APP_ROOT_MODULES))
        for p in CONFTESTS
    }
    assert all(p.is_file() for p in CONFTESTS)
    assert not any(reached.values()), (
        "a conftest imports the app's composition root, which puts every test beneath it "
        f"back in reach of every server module (BigRfc-1): {reached}"
    )
