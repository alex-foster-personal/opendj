"""Shared fixtures for CI plan narrow tests (#11001 split)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from scripts.ci_plan import Change, Config, Plan, Scope, Verdict, plan
from scripts.ci_plan_narrow import Reach, narrow

# web depends on core and docs; raw on core, as the derived `dependents` in ci/test-scopes.yml say.
CONFIG = Config(
    (),
    ("tests/*.py",),
    (
        Scope("core", ("apps/core/",), ("tests/core/",), ("raw", "web")),
        Scope("web", ("apps/web/",), ("tests/web/",)),
        Scope("docs", ("docs/",), (), ("web",), mentions=("docs",)),
        Scope("raw", ("apps/raw/",), ("tests/raw/",)),
        Scope("x", ("apps/x/",), ("tests/x/",)),  # two idle scopes keep three under the cap
        Scope("y", ("apps/y/",), ("tests/y/",)),
    ),
)
MODULES = (
    "tests/test_root.py",
    "tests/core/test_core.py",
    "tests/web/test_uses_core.py",
    "tests/web/test_reads_docs.py",
    "tests/web/test_unrelated.py",
    "tests/raw/test_raw.py",
)


def _reach(**files: Reach) -> dict[str, Reach]:
    unrelated = Reach(frozenset({"apps/web/views.py"}), frozenset({"hello"}), frozenset())
    return {module: files.get(Path(module).stem, unrelated) for module in MODULES}


def _narrowed(paths: tuple[str, ...], index: Mapping[str, Reach | None], guards: frozenset[str] = frozenset()) -> Plan:
    changes = tuple(Change("M", p) for p in paths)
    return narrow(plan(changes, CONFIG), changes, CONFIG, MODULES, index, guards)


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_text(text)


DECLARED = 'def _contains_rb_parity_marker(path):\n    return list(path.rglob("test_*.py"))\n'

_SCANS_PY = 'REPO = Path(__file__).parents[2]\nFILES = [p for p, _, _ in {call}(REPO) if p.endswith(".py")]\n'

RAW = {"apps/raw/__init__.py": "", "apps/raw/worker.py": "import os\n", "apps/web/__init__.py": ""}

LONG_DIRS = "/".join(("tools", "a" * 70, "b" * 70, "c" * 70))
