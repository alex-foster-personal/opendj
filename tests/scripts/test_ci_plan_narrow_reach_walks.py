"""[if] read_reach_index misses walked directories [then] fail, [else stop]."""

import posixpath
import sys
from pathlib import Path

import pytest

from scripts.ci_plan import REPO
from scripts.ci_plan_narrow import DECLARED_WALKS, declared_walk_targets, read_reach_index
from tests.scripts.test_ci_plan_narrow_support import DECLARED, _SCANS_PY, _write

pytestmark = pytest.mark.requirement("OPS-16")


@pytest.mark.parametrize(
    ("scan", "walked"),
    [
        ('ROOTS = (REPO / "apps",)\nFILES = [p for r in ROOTS for p in r.rglob("*.py")]\n', {"."}),
        ('FILES = list((REPO / "apps/core").glob("*.py"))\n', {"apps/core"}),
        ('FILES = glob.glob("apps/**/*.py", recursive=True)\n', {"apps"}),
        ('FILES = [p for p in REPO.rglob("*.py")]\n', {"."}),
        ('FILES = [f for f in os.listdir("./apps/") if f.endswith(".py")]\n', {"apps"}),
        ('FILES = list((REPO / "apps/core").rglob("*.json"))\n', set()),
        ('OUT = subprocess.run(["git", "ls-files", "apps"], capture_output=True)\n', {"."}),
        (
            'OUT = subprocess.run(["git", "ls-files"], capture_output=True, text=True)\nPY = [n for n in OUT.stdout.split() if n.endswith(".py")]\n',
            {"."},
        ),
        ('OUT = subprocess.check_output("git ls-files -z".split(), text=True)\n', {"."}),
        ('ROOT = REPO / "apps"\nTREES = [ast.walk(ast.parse(""))]\n', set()),
        ('ROOT = REPO / "apps"\n', set()),
        ('FILES = list(REPO.rglob("*.json"))\n', set()),
        ('FILES = list(Path(DRIVE).rglob("*"))\n', set()),
        ('FILES = list(REPO.rglob("**/test_*.py"))\n', {"."}),
        ('DOCS = REPO / "apps"\nFILES = list(REPO.rglob("*.py"))\n', {"."}),
        ('FILES = [p for p, _, _ in os.walk(REPO) if p.endswith(".py")]\nDOCS = "apps"\n', {"."}),
        ('def scan(path):\n    return list(path.rglob("test_*.py"))\nVENV = REPO / "apps"\n', {"."}),
        ('DOCS = "apps/core"\ndef scan(path):\n    return list(path.rglob("*.py"))\nFILES = scan(REPO)\n', {"."}),
        ('FIX = Path(__file__).parent / "fixtures"\nFILES = list(FIX.rglob("*.py"))\n', {"tests/web/fixtures"}),
        ('ROOT = REPO / "apps"\ndef scan(ROOT):\n    return list(ROOT.rglob("*.py"))\n', {"."}),
        ('FILES = [p for p in Path("apps").rglob("*.py")]\n', {"apps"}),
        ('APPS = Path(__file__).parents[2] / "apps"\nFILES = list(APPS.rglob("*.py"))\n', {"apps"}),
        (
            'TOP: Path = Path(__file__).parents[2]\nDOCS = REPO / "apps"\nFILES = list(TOP.rglob("*.py"))\n',
            {"."},
        ),
        (
            'HERE = Path(__file__).parent\nTOP = HERE.parent.parent\nDOCS = "apps"\nFILES = list(TOP.rglob("*.py"))\n',
            {"."},
        ),
        ('DOCS = "apps"\nif (TOP := Path(__file__).parents[2]):\n    FILES = list(TOP.rglob("*.py"))\n', {"."}),
        (
            'from os import walk as scan\nDOCS = "apps"\nFILES = [p for p, _, _ in scan(REPO) if p.endswith(".py")]\n',
            {"."},
        ),
        ('scan = os.walk\nDOCS = "apps"\nFILES = [p for p, _, _ in scan(REPO) if p.endswith(".py")]\n', {"."}),
        ('from glob import glob as find\nFILES = find("apps/**/*.py", recursive=True)\n', {"apps"}),
        ('FILES = list(Path().rglob("*.py"))\n', {"."}),  # `Path()` is `Path(".")` (Sol on #7495)
        ('FILES = [p for p, _, _ in os.walk(Path()) if p.endswith(".py")]\n', {"."}),
        ('FILES = list((Path() / "apps").rglob("*.py"))\n', {"apps"}),
        ('FILES = list((Path(".") / "apps").rglob("*.py"))\n', {"apps"}),
    ],
)
def test_reach_records_the_directories_a_reached_file_walks(tmp_path: Path, scan: str, walked: set[str]) -> None:
    """A directory counts only where the same file walks one, and the root only for a Python-file
    pattern that names no directory: most files spell "tests" or "scripts" for other reasons."""
    _write(
        tmp_path,
        {
            "apps/core/model.py": "",
            "tests/web/helper.py": f"import ast, glob, os, subprocess\nfrom pathlib import Path\nREPO = Path(__file__).parents[2]\n{scan}",
            "tests/web/test_a.py": "from tests.web import helper\n",
        },
    )
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and reach.walked == frozenset(walked)


_SCANS_PY = 'REPO = Path(__file__).parents[2]\nFILES = [p for p, _, _ in {call}(REPO) if p.endswith(".py")]\n'


@pytest.mark.parametrize(
    ("helpers", "test_imports", "call", "walked"),
    [
        ({"tests/web/helper.py": "from os import walk as scan\n"}, "from tests.web.helper import scan", "scan", {"."}),
        ({"tests/web/helper.py": "import os\nscan = os.walk\n"}, "from tests.web.helper import scan", "scan", {"."}),
        (
            {
                "tests/web/base.py": "from os import walk as scan\n",
                "tests/web/helper.py": "from tests.web.base import scan\n",
            },
            "from tests.web.helper import scan",
            "scan",
            {"."},
        ),
        ({"tests/web/helper.py": "from os import walk as scan\n"}, "from .helper import scan as find", "find", {"."}),
        (
            {"tests/web/helper.py": "from os import walk as scan\n"},
            "from tests.web import helper",
            "helper.scan",
            {"."},
        ),
        ({"tests/web/helper.py": "from os import walk as scan\n"}, "import tests.web.helper as h", "h.scan", {"."}),
        (
            {"tests/web/a.py": "from tests.web.b import scan\n", "tests/web/b.py": "from tests.web.a import scan\n"},
            "from tests.web.a import scan",
            "scan",
            {"."},
        ),
        (
            {"tests/web/helper.py": "def scan(path):\n    return []\n"},
            "from tests.web.helper import scan",
            "scan",
            set(),
        ),
        ({"tests/web/helper.py": "from os import walk as scan\n"}, "from tests.web.helper import *", "scan", {"."}),
        ({"tests/web/helper.py": "from os import walk as scan\n"}, "from .helper import *", "scan", {"."}),
        (
            {
                "tests/web/base.py": "from os import walk as scan\n",
                "tests/web/helper.py": "from tests.web.base import *\n",
            },
            "from tests.web.helper import *",
            "scan",
            {"."},
        ),
        (
            {"tests/web/a.py": "from tests.web.b import *\n", "tests/web/b.py": "from tests.web.a import *\n"},
            "from tests.web.a import *",
            "scan",
            {"."},
        ),
        ({"tests/web/helper.py": "def scan(path):\n    return []\n"}, "from tests.web.helper import *", "scan", set()),
    ],
    ids=[
        "imported-alias",
        "imported-rebinding",
        "re-export-chain",
        "relative-import-renamed",
        "module-attribute",
        "module-alias-attribute",
        "import-cycle",
        "imported-non-walker",
        "star-import",
        "relative-star-import",
        "star-re-export-chain",
        "star-import-cycle",
        "star-imported-non-walker",
    ],
)
def test_a_walker_alias_imported_from_a_repository_module_walks(
    tmp_path: Path, helpers: dict[str, str], test_imports: str, call: str, walked: set[str]
) -> None:
    """Sol on #7495 (twice). A helper exporting `scan` as an alias of `os.walk` holds no call, and the
    test calling `scan(REPO)` bound no walker, so neither file recorded a walk and the scanner could
    be dropped. A name imported from a repository module is a walker where that module binds it as
    one, through re-exports; a name caught in an import cycle counts as one. A star import takes
    every walker the module binds (Sol on #7495), and one caught in a cycle walks the root."""
    files = {
        "apps/core/model.py": "",
        "tests/web/__init__.py": "",
        "tests/web/test_a.py": f"from pathlib import Path\n{test_imports}\n" + _SCANS_PY.format(call=call),
        **helpers,
    }
    _write(tmp_path, files)
    reach = read_reach_index(tmp_path, ("tests/web/test_a.py",))["tests/web/test_a.py"]
    assert reach is not None and reach.walked == frozenset(walked)
