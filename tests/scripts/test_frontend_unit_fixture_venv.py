"""The frontend unit gate provisions the fixture-server venv before node --test (fresh clone, Sat 5 Dec 2026).

Regression lines:
  - if a unit run starts node --test before ensure:fixture-venv then a cold clone races
    parallel `uv run` venv builds and about 43 analysis-source tests fail, broken
  - if the ensure:fixture-venv script entry points anywhere but the helper then broken
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND = REPO_ROOT / "apps" / "webui" / "frontend"


def _scripts() -> dict[str, str]:
    return json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))["scripts"]


def test_ensure_fixture_venv_script_exists() -> None:
    assert _scripts()["ensure:fixture-venv"] == "node scripts/ensure-fixture-venv.mjs"
    assert (FRONTEND / "scripts" / "ensure-fixture-venv.mjs").is_file()


@pytest.mark.parametrize("name", ["test:unit", "test:unit:files", "test:unit:slow", "test:unit:all"])
def test_unit_runs_provision_the_venv_before_node_test(name: str) -> None:
    script = _scripts()[name]
    assert "pnpm run ensure:fixture-venv" in script
    assert script.index("pnpm run ensure:fixture-venv") < script.index("node --experimental-strip-types --test")
