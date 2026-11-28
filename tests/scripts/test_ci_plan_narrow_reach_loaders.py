"""[if] read_reach_index misnames modules or loaders [then] fail, [else stop]."""

import sys
from pathlib import Path

import pytest

from scripts.ci_plan_narrow import read_reach_index
from tests.scripts.test_ci_plan_narrow_support import LONG_DIRS, RAW, _write

pytestmark = pytest.mark.requirement("OPS-16")


@pytest.mark.parametrize(
    ("spelled", "target"),
    [("tools.worker", "tools/worker.py"), ("worker", "worker.py"), ("tools.pkg", "tools/pkg/__main__.py")],
)
def test_reach_follows_a_module_name_outside_the_import_packages(tmp_path: Path, spelled: str, target: str) -> None:
    """`python -m tools.worker` runs `tools/worker.py`; a module name is bounded by the files that
    exist, not by four package roots (Sol on #7495)."""
    _write(
        tmp_path,
        {
            "tools/worker.py": "import os\n",
            "worker.py": "import os\n",
            "tools/pkg/__init__.py": "",
            "tools/pkg/__main__.py": "import os\n",
            "tests/web/test_a.py": f'CMD = ["python", "-m", "{spelled}"]\n',
        },
    )
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and target in reach.files


LONG_DIRS = "/".join(("tools", "a" * 70, "b" * 70, "c" * 70))  # a 222-character path, each part a short name


@pytest.mark.parametrize(
    ("spelled", "target"),
    [
        ('["python", "-m", "tools.beat-grid"]', "tools/beat-grid.py"),
        ('["python", "-m", "tools.2fast"]', "tools/2fast.py"),
        ('["python", "-m", "tools.beat grid"]', "tools/beat grid.py"),
        ('"tools/beat grid.py"', "tools/beat grid.py"),
        ('"./tools/beat grid.py"', "tools/beat grid.py"),
        (f'"{LONG_DIRS}/worker.py"', f"{LONG_DIRS}/worker.py"),
    ],
    ids=["hyphen-module", "digit-module", "space-module", "space-path", "space-path-normalized", "long-path"],
)
def test_a_literal_root_that_is_no_identifier_or_short_path_still_names_its_file(
    tmp_path: Path, spelled: str, target: str
) -> None:
    """Sol on #7495. `python -m tools.beat-grid` runs `tools/beat-grid.py`, and carry already reads
    such a name; a `.py` path may hold spaces or run past 200 characters. Each literal is normalized
    and held inside the checkout, then bounded by the files that exist, not by its spelling."""
    _write(
        tmp_path,
        {
            "tools/__init__.py": "",
            target: "import os\n",
            "tests/web/test_a.py": f"CMD = {spelled}\n",
        },
    )
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and target in reach.files


@pytest.mark.parametrize(
    "spelled",
    [
        '"tools/missing grid.py"',  # no such file
        '["python", "-m", "tools.missing-grid"]',  # no such module
        '"../tools/beat grid.py"',  # beside the checkout, where the file exists
        f'"tools/{"x" * 300}.py"',  # a part too long for any file name: no file, and no error
        f'["python", "-m", "tools.{"x" * 300}"]',
        '"tools/a\\\\b.py"',  # a backslash part: `tools/a/b.py` on Windows, so neither host reaches it
    ],
    ids=["missing-path", "missing-module", "outside", "overlong-path", "overlong-module", "backslash-part"],
)
def test_a_literal_root_naming_no_file_in_the_checkout_reaches_nothing(tmp_path: Path, spelled: str) -> None:
    """Controls for the test above: existence and the checkout still bound every literal."""
    _write(tmp_path, {"tools/beat grid.py": "import os\n"})
    repo = tmp_path / "repo"
    _write(
        repo,
        {
            "tools/a/b.py": "import os\n",  # no `tools/__init__.py`, which `-m tools.x` would import on the way
            "tests/web/test_a.py": f"CMD = {spelled}\n",
        },
    )
    reach = read_reach_index(repo, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and reach.files == frozenset({"tests/web/test_a.py"})


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="writes files named `C:probe.py` and `a\\b.py`: on Windows a data stream and a separator",
)
@pytest.mark.parametrize(
    ("spelled", "file"),
    [
        ('"tools/a\\\\b.py"', "tools/a\\b.py"),
        ('"tools/C:probe.py"', "tools/C:probe.py"),
        ('["python", "-m", "tools.a\\\\b"]', "tools/a\\b/__main__.py"),
        ('["python", "-m", "tools.C:probe"]', "tools/C:probe/__main__.py"),
    ],
    ids=["backslash-path", "drive-path", "backslash-module", "drive-module"],
)
def test_a_literal_root_with_a_windows_separator_or_drive_part_reaches_no_file(
    tmp_path: Path, spelled: str, file: str
) -> None:
    """Sol on #7495. On POSIX the file exists under that odd name, so a reach to it would show; on
    Windows the same literal names another file or a data stream, so each part must be one plain
    component under both hosts' rules and plans do not depend on the host."""
    _write(tmp_path, {file: "import os\n", "tests/web/test_a.py": f"CMD = {spelled}\n"})
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and reach.files == frozenset({"tests/web/test_a.py"})


def test_reach_collects_the_literals_of_every_module_reached(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "tests/support/paths.py": 'GUIDE = "docs/guide.md"\n',
            "tests/web/test_a.py": "from tests.support import paths\n",
        },
    )
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and "docs/guide.md" in reach.literals


def test_an_unparsable_module_in_the_reach_makes_it_unreadable(tmp_path: Path) -> None:
    _write(tmp_path, {"apps/web/broken.py": "def (:\n", "tests/web/test_a.py": "from apps.web import broken\n"})
    assert read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"] is None


RAW = {"apps/raw/__init__.py": "", "apps/raw/worker.py": "import os\n", "apps/web/__init__.py": ""}


@pytest.mark.parametrize(
    "load",
    [
        'importlib.import_module(".worker", "apps.raw")',
        'importlib.import_module(".worker", package="apps.raw")',
        'importlib.import_module("..raw.worker", "apps.web")',
        'importlib.import_module("apps.raw.worker", "tools")',
        '__import__("apps.raw", fromlist=["worker"])',  # each entry may be a submodule
    ],
)
def test_a_relative_load_reaches_what_its_literal_package_resolves_to(tmp_path: Path, load: str) -> None:
    """`import_module(".worker", "apps.raw")` runs `apps/raw/worker.py`, which no literal spells
    whole (Sol on #7495)."""
    _write(tmp_path, {**RAW, "tests/web/test_a.py": f"import importlib\nMOD = {load}\n"})
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and "apps/raw/worker.py" in reach.files


@pytest.mark.parametrize(
    "load",
    [
        'importlib.import_module(".worker", PACKAGE)',
        'importlib.import_module(".worker")',
        'importlib.import_module("...worker", "apps.raw")',  # beyond the top-level package
        'importlib.import_module(NAME, "apps.raw")',
        '__import__("worker", globals(), None, [], 1)',  # level 1: relative to the caller
        '__import__("apps.raw", fromlist=["*"])',  # the submodules `__all__` lists
    ],
)
def test_a_load_whose_target_is_not_exact_keeps_the_module(tmp_path: Path, load: str) -> None:
    _write(tmp_path, {**RAW, "tests/web/test_a.py": f"import importlib\nMOD = {load}\n"})
    assert read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"] is None


@pytest.mark.parametrize(
    ("source", "kept"),
    [
        ('from importlib import import_module as load\nMOD = load(".worker", "apps.raw")\n', True),
        ('import importlib\nload = importlib.import_module\nMOD = load(".worker", "apps.raw")\n', True),
        ("import importlib\nMODS = list(map(importlib.import_module, NAMES))\n", True),
        ("import builtins\nload = builtins.__import__\n", True),
        ('from importlib import import_module\nMOD = import_module(".worker", "apps.raw")\n', False),
        ('import importlib as il\nMOD = il.import_module(".worker", "apps.raw")\n', False),
    ],
)
def test_a_loader_called_by_another_name_keeps_the_module(tmp_path: Path, source: str, kept: bool) -> None:
    """An alias or a reference the reader cannot follow to its call may load anything, so the
    module is kept; a call by the loader's own name, through any module alias, is resolved
    (Sol on #7495)."""
    _write(tmp_path, {**RAW, "tests/web/test_a.py": source})
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert (reach is None) if kept else (reach is not None and "apps/raw/worker.py" in reach.files)


def test_a_lone_computed_load_is_the_stated_floor(tmp_path: Path) -> None:
    """`import_module(name)` with one computed argument names nothing to follow: the ADR's floor,
    so the reach stands without it."""
    loader = "import importlib\ndef load(name):\n    return importlib.import_module(name)\n"
    _write(tmp_path, {**RAW, "tests/web/test_a.py": loader})
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and "apps/raw/worker.py" not in reach.files
