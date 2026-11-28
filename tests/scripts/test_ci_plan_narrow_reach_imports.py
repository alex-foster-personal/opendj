"""[if] read_reach_index misreads imports or literals [then] fail, [else stop]."""

import posixpath
import sys
from pathlib import Path

import pytest

from scripts.ci_plan import REPO
from scripts.ci_plan_narrow import DECLARED_WALKS, declared_walk_targets, read_reach_index
from tests.scripts.test_ci_plan_narrow_support import DECLARED, _write

pytestmark = pytest.mark.requirement("OPS-16")


def test_reach_follows_imports_transitively_and_the_conftest_chain(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "apps/core/model.py": "import os\n",
            "apps/web/views.py": "from apps.core import model\n",
            "apps/raw/thing.py": "import os\n",
            "tests/web/conftest.py": "import apps.raw.thing\n",
            "tests/web/test_a.py": "from apps.web import views\n",
        },
    )
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None
    assert {"apps/core/model.py", "apps/web/views.py", "apps/raw/thing.py"} <= reach.files


def test_reach_follows_the_package_initializers_pytest_runs_first(tmp_path: Path) -> None:
    """pytest imports `tests/web/__init__.py` before collecting a module beneath it (round 15)."""
    _write(
        tmp_path,
        {
            "apps/raw/thing.py": "import os\n",
            "tests/__init__.py": "",
            "tests/web/__init__.py": "import apps.raw.thing\n",
            "tests/web/test_a.py": "import os\n",
        },
    )
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and "apps/raw/thing.py" in reach.files


def test_reach_follows_a_module_a_literal_names(tmp_path: Path) -> None:
    """A test that runs `python -m apps.raw.cli` or opens `apps/raw/job.py` reaches them without an import."""
    _write(
        tmp_path,
        {
            "apps/raw/cli.py": "from apps.raw import helper\n",
            "apps/raw/helper.py": "import os\n",
            "apps/raw/job.py": "import os\n",
            "tests/raw/test_a.py": 'ARGS = ["-m", "apps.raw.cli"]\nJOB = "apps/raw/job.py"\n',
        },
    )
    reach = read_reach_index(tmp_path, ("tests/raw/test_a.py",))["tests/raw/test_a.py"]
    assert reach is not None
    assert {"apps/raw/cli.py", "apps/raw/helper.py", "apps/raw/job.py"} <= reach.files


def test_reach_follows_the_main_module_of_a_package_a_literal_names(tmp_path: Path) -> None:
    """`python -m apps.raw` runs `apps/raw/__main__.py`, as round 19 reads `run_module` (Codex on #7495)."""
    _write(
        tmp_path,
        {
            "apps/raw/__init__.py": "",
            "apps/raw/__main__.py": "from apps.raw import helper\n",
            "apps/raw/helper.py": "import os\n",
            "tests/raw/test_a.py": 'ARGS = ["-m", "apps.raw"]\n',
        },
    )
    reach = read_reach_index(tmp_path, ("tests/raw/test_a.py",))["tests/raw/test_a.py"]
    assert reach is not None
    assert {"apps/raw/__main__.py", "apps/raw/helper.py"} <= reach.files


@pytest.mark.parametrize(
    "target",
    [
        'ROOT / "scripts" / "worker.py"',
        'os.path.join(ROOT, "scripts", "worker.py")',
        'Path(ROOT, "scripts", "worker.py")',
        'ROOT.joinpath("scripts", "worker.py")',
        'Path("scripts") / "worker.py"',
        'Path("scripts").joinpath("worker.py")',
        '(ROOT / "scripts").joinpath("worker.py")',
        'ROOT.joinpath("scripts") / "worker.py"',
    ],
)
def test_reach_follows_a_python_file_a_constant_path_join_names(tmp_path: Path, target: str) -> None:
    """`REPO_ROOT / "scripts" / "worker.py"` spells no whole path, yet the test runs that file (Codex on #7495)."""
    _write(
        tmp_path,
        {
            "scripts/worker.py": "from scripts import helper\n",
            "scripts/helper.py": "import os\n",
            "tests/webui/test_a.py": f"import os\nfrom pathlib import Path\nROOT = Path(__file__).parents[2]\nWORKER = {target}\n",
        },
    )
    reach = read_reach_index(tmp_path, ("tests/webui/test_a.py",))["tests/webui/test_a.py"]
    assert reach is not None
    assert {"scripts/worker.py", "scripts/helper.py"} <= reach.files
    assert "scripts/worker.py" in reach.literals, "a joined path is matched against mention needles too"


def test_a_path_join_with_a_runtime_segment_names_nothing(tmp_path: Path) -> None:
    """Only the trailing run of constants is joined: `ROOT / "scripts" / name / "worker.py"` is unresolved."""
    _write(
        tmp_path,
        {
            "scripts/worker.py": "import os\n",
            "tests/webui/test_a.py": 'from pathlib import Path\nROOT = Path(".")\nname = "x"\nW = ROOT / "scripts" / name / "worker.py"\n',
        },
    )
    reach = read_reach_index(tmp_path, ("tests/webui/test_a.py",))["tests/webui/test_a.py"]
    assert reach is not None and "scripts/worker.py" not in reach.files


def test_reach_resolves_a_relative_import_in_an_ancestor_conftest(tmp_path: Path) -> None:
    """Ancestor paths are POSIX on every OS, so `from .real import x` in `tests/a/conftest.py` resolves
    inside `tests.a` (Codex on #7495: Windows backslashes broke the relative resolution)."""
    _write(
        tmp_path,
        {
            "tests/__init__.py": "",
            "tests/a/__init__.py": "",
            "tests/a/conftest.py": "from .real import x\n",
            "tests/a/real.py": "x = 1\n",
            "tests/a/b/test_z.py": "import os\n",
        },
    )
    reach = read_reach_index(tmp_path, ("tests/a/b/test_z.py",))["tests/a/b/test_z.py"]
    assert reach is not None and "tests/a/real.py" in reach.files
    assert all("\\" not in f for f in reach.files)


@pytest.mark.parametrize(
    "program",
    [
        '("from apps.web import app as m\\n" "m.build()\\n")',
        'textwrap.dedent("""\\n    import apps.web.app\\n    apps.web.app.build()\\n""")',
    ],
)
def test_reach_follows_the_imports_of_a_program_held_as_a_string(tmp_path: Path, program: str) -> None:
    """`[sys.executable, "-c", BOOT]` runs the program the literal holds: its imports are the module's
    reach (Codex on #7495: `tests/cloudsync/test_dev_cloudsync_guard.py` boots the web app this way)."""
    _write(
        tmp_path,
        {
            "apps/web/app.py": "from apps.web import views\n",
            "apps/web/views.py": "import os\n",
            "tests/cloudsync/test_a.py": (
                "import subprocess, sys, textwrap\n"
                f"BOOT = {program}\n"
                "def test_boot():\n"
                '    subprocess.run([sys.executable, "-c", BOOT], check=True)\n'
            ),
        },
    )
    reach = read_reach_index(tmp_path, ("tests/cloudsync/test_a.py",))["tests/cloudsync/test_a.py"]
    assert reach is not None
    assert {"apps/web/app.py", "apps/web/views.py"} <= reach.files


def test_text_that_mentions_import_but_is_no_program_is_ignored(tmp_path: Path) -> None:
    """An error message is not a program: it neither adds reach nor makes the module unreadable."""
    _write(
        tmp_path,
        {
            "apps/web/views.py": "import os\n",
            "tests/web/test_a.py": 'MESSAGE = "cannot import name x from apps.web.views"\n',
        },
    )
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and reach.files == frozenset({"tests/web/test_a.py"})


@pytest.mark.parametrize("spelled", ["./scripts/worker.py", "tests/../scripts/worker.py"])
def test_a_literal_path_is_normalized_before_it_names_a_root(tmp_path: Path, spelled: str) -> None:
    """`./scripts/worker.py` and `tests/../scripts/worker.py` run `scripts/worker.py` (Sol on #7495)."""
    _write(tmp_path, {"scripts/worker.py": "import os\n", "tests/web/test_a.py": f'W = "{spelled}"\n'})
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and "scripts/worker.py" in reach.files


@pytest.mark.parametrize(
    "target",
    [
        'Path("/scripts", "worker.py")',
        'os.path.join(ROOT, "/scripts", "worker.py")',
        'ROOT / "/scripts" / "worker.py"',
        'Path("tests", "/scripts", "worker.py")',
    ],
)
def test_an_absolute_segment_in_a_join_leaves_the_repository(tmp_path: Path, target: str) -> None:
    """An absolute segment restarts the path, as `os.path.join` and `Path` do, so it names nothing (Sol on #7495)."""
    _write(
        tmp_path,
        {
            "scripts/worker.py": "import os\n",
            "tests/scripts/worker.py": "import os\n",
            "tests/web/test_a.py": f"import os\nfrom pathlib import Path\nROOT = Path(__file__).parents[2]\nW = {target}\n",
        },
    )
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and not {"scripts/worker.py", "tests/scripts/worker.py"} & reach.files


@pytest.mark.parametrize("spelled", ["tools/worker.py", "private-path-redacted", "./tools/worker.py"])
def test_a_literal_path_outside_the_import_packages_names_a_root(tmp_path: Path, spelled: str) -> None:
    """A test may run any repository Python file by path, not only one under `apps`, `scripts`, `ops`
    or `tests` (Sol on #7495)."""
    _write(
        tmp_path,
        {
            "tools/worker.py": "import os\n",
            "private-path-redacted": "import os\n",
            "tests/web/test_a.py": f'W = "{spelled}"\n',
        },
    )
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and posixpath.normpath(spelled) in reach.files


@pytest.mark.parametrize(
    "spelled", ["../scripts/worker.py", "../tools/worker.py", "{outside}/tools/worker.py", "/scripts/worker.py"]
)
def test_a_literal_path_outside_the_repository_names_nothing(tmp_path: Path, spelled: str) -> None:
    """The escaping targets exist, beside the repository, so only the path check can reject them."""
    _write(tmp_path, {"scripts/worker.py": "import os\n", "tools/worker.py": "import os\n"})
    repo = tmp_path / "repo"
    literal = spelled.format(outside=tmp_path.as_posix())
    _write(
        repo,
        {
            "scripts/worker.py": "import os\n",
            "tools/worker.py": "import os\n",
            "tests/web/test_a.py": f'W = "{literal}"\n',
        },
    )
    reach = read_reach_index(repo, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and reach.files == frozenset({"tests/web/test_a.py"})


DECLARED = 'def _contains_rb_parity_marker(path):\n    return list(path.rglob("test_*.py"))\n'


@pytest.mark.parametrize(
    ("conftest", "walked"),
    [
        (DECLARED, set()),
        (DECLARED + 'def scan(path):\n    return list(path.rglob("*.py"))\n', {"."}),
        (DECLARED + 'FILES = list(Path(__file__).parent.rglob("*.py"))\n', {"tests"}),
        ('def owned(path):\n    return list(path.rglob("test_*.py"))\n', {"."}),
    ],
)
def test_a_declared_walk_exempts_only_its_own_call(tmp_path: Path, conftest: str, walked: set[str]) -> None:
    """`tests/conftest.py`'s collection hook walks a parameter; every other walk in the file still
    counts, so a scanner added beside it is not exempted with it (Sol on #7495)."""
    _write(tmp_path, {"tests/conftest.py": "from pathlib import Path\n" + conftest, "tests/web/test_a.py": ""})
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and "tests/conftest.py" in reach.files and reach.walked == frozenset(walked)


def test_a_declared_function_name_exempts_nothing_in_another_file(tmp_path: Path) -> None:
    """The declaration is a file and a function: the same name elsewhere still walks the root."""
    _write(tmp_path, {"tests/conftest.py": "", "tests/web/test_a.py": "from pathlib import Path\n" + DECLARED})
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and reach.walked == frozenset({"."})


@pytest.mark.parametrize(
    ("conftest", "targets"),
    [
        (DECLARED + 'FILES = list(Path(__file__).parent.rglob("*.py"))\n', [None]),
        ('def _contains_rb_parity_marker(path):\n    return list(Path(__file__).parent.rglob("*.py"))\n', ["tests"]),
        (DECLARED + 'def _contains_rb_parity_marker(path):\n    return list(path.glob("*.py"))\n', [None, None]),
    ],
)
def test_the_declared_walk_guard_reads_only_the_named_function(conftest: str, targets: list[str | None]) -> None:
    """The guard sees the declared function's walks alone, resolved: a walk elsewhere in the file
    is not its business, and a resolvable or second walk inside it fails the real-tree guard."""
    text = "from pathlib import Path\n" + conftest
    assert declared_walk_targets(text, "tests/conftest.py", "_contains_rb_parity_marker") == targets


@pytest.mark.parametrize(("declared", "function"), sorted(DECLARED_WALKS.items()))
def test_a_declared_walk_is_one_unresolved_call_on_the_real_tree(declared: str, function: str) -> None:
    """The declaration names one call: the function must hold exactly one walk, and the resolver
    must be unable to place it. A second walk there, or a resolvable one, needs the entry reviewed."""
    text = (REPO / declared).read_text(encoding="utf-8")
    assert declared_walk_targets(text, declared, function) == [None]
