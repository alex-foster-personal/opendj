"""SCRIPTS-11334 / SCRIPTS-14805: TEST disposition validates targets by running them.

[if] a skipped pytest TEST target is proposed [then] validation refuses it, [else stop].
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import prompt_disposition as disp
from scripts import prompt_targets as targets

pytestmark = pytest.mark.requirement("SCRIPTS-11334")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DOC = '    """[if] the cited behavior regresses [then] this test fails, [else stop]."""'
_MARKED = 'pytestmark = pytest.mark.requirement("SCRIPTS-11334")'


def _test(name: str, *decorators: str, args: str = "") -> list[str]:
    return [*decorators, f"def {name}({args}):", _DOC, "", ""]


_MARKS = [
    "import sys",
    "",
    "import pytest",
    "",
    _MARKED,
    "",
    "",
    *_test("test_plain"),
    *_test("test_skip", '@pytest.mark.skip(reason="literal skip")'),
    *_test("test_skipif_true", '@pytest.mark.skipif(True, reason="true here")'),
    "class _Base:",
    '    pytestmark = pytest.mark.skip(reason="base class mark")',
    "",
    "",
    "class TestInherits(_Base):",
    *["    " + line for line in _test("test_inherited", args="self")],
]
_MODULES = {
    "tests/test_marks.py": _MARKS,
}


@pytest.fixture(scope="module")
def checkout(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Disposable checkout with synthetic pytest modules and a real reqs.json."""
    root = tmp_path_factory.mktemp("disp-pytest-run") / "checkout"
    for rel, lines in _MODULES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("\n".join(lines) + "\n", encoding="utf-8")
    shutil.copy(PROJECT_ROOT / "reqs.json", root / "reqs.json")
    return root


def test_skip_marked_pytest_node_is_refused(checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a TEST target is a pytest node under @pytest.mark.skip [then] exit 2 naming skip, [else stop]."""
    target = "tests/test_marks.py::test_skip"
    with pytest.raises(SystemExit) as exc:
        disp._validated_target(checkout, "TEST", target)
    assert exc.value.code == disp.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "skipped test:" in err and target in err and "literal skip" in err


def test_always_true_skipif_pytest_node_is_refused(checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a TEST target's skipif is true on every runner [then] exit 2, [else stop]."""
    target = "tests/test_marks.py::test_skipif_true"
    with pytest.raises(SystemExit) as exc:
        disp._validated_target(checkout, "TEST", target)
    assert exc.value.code == disp.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "skipped test:" in err and target in err and "true here" in err


def test_inherited_suite_skip_pytest_node_is_refused(checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a TEST target is skipped by an inherited suite skip [then] exit 2, [else stop]."""
    target = "tests/test_marks.py::TestInherits::test_inherited"
    with pytest.raises(SystemExit) as exc:
        disp._validated_target(checkout, "TEST", target)
    assert exc.value.code == disp.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "skipped test:" in err and target in err and "base class mark" in err


def test_running_pytest_node_that_passes_validates(checkout: Path) -> None:
    """[if] a TEST target pytest node runs and passes under pytest -p no:randomly -rs [then] ok, [else stop]."""
    target = "tests/test_marks.py::test_plain"
    assert disp._validated_target(checkout, "TEST", target) == target


def test_collect_only_alone_is_insufficient_for_skipped_node(checkout: Path) -> None:
    """[if] collection-only is the only check for a skippable node [then] refuse is wrong, [else stop]."""
    target = "tests/test_marks.py::test_skip"
    assert targets.collect_only_lists_node(checkout, target)
    assert targets._run_pytest_node(checkout, target)[0] == "skipped"
    with pytest.raises(SystemExit):
        disp._validated_target(checkout, "TEST", target)


def test_validation_runs_pytest_not_collect_only(checkout: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] validation only used --collect-only [then] skipped nodes could pass, [else stop]."""
    calls: list[list[str]] = []
    real_run = subprocess.run

    def record_run(cmd: list[str], **kwargs):  # type: ignore[no-untyped-def]
        calls.append(list(cmd))
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", record_run)
    target = "tests/test_marks.py::test_plain"
    disp._validated_target(checkout, "TEST", target)
    run_argv = next(c for c in calls if "-m" in c and "pytest" in c and "--collect-only" not in c)
    assert "-rs" in run_argv and "no:randomly" in " ".join(run_argv)
    assert target in run_argv


@pytest.mark.requirement("SCRIPTS-14805")
@patch("scripts.prompt_targets.subprocess.run")
@patch("scripts.prompt_targets.shutil.which", return_value=r"C:\Tools\pnpm.cmd")
def test_run_js_tool_uses_resolved_pnpm_executable(mock_which, mock_run) -> None:
    """[if] which resolves pnpm.cmd [then] subprocess argv0 is that path, [else stop]."""
    mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
    frontend = PROJECT_ROOT / "apps/webui/frontend"
    targets._run_js_tool(frontend, ["vitest", "--version"], env_extra={})
    argv = mock_run.call_args[0][0]
    assert argv[0] == r"C:\Tools\pnpm.cmd"
    assert argv[1:] == ["exec", "vitest", "--version"]


_JS_VITEST = """import { describe, test } from 'vitest';

// requirement: SCRIPTS-11334
// [if] x [then] y, [else stop].

test('test_plain_vitest', () => {});

describe.skip('skipped suite', () => {
  test('test_nested_skip_vitest', () => {});
});
"""

_JS_PLAYWRIGHT = """import { test } from '@playwright/test';

// requirement: SCRIPTS-11334
// [if] x [then] y, [else stop].

test('test_plain_playwright', async () => {});

test.describe.skip('skipped suite', () => {
  test('test_nested_skip_playwright', async () => {});
});

test.describe.fixme('fixme suite', () => {
  test('test_nested_fixme_playwright', async () => {});
});
"""


@pytest.fixture(scope="module")
def js_checkout(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Disposable checkout with vitest and Playwright specs and a real node_modules."""
    if shutil.which("pnpm") is None:
        pytest.skip("UNAVAILABLE: pnpm is not on PATH")
    root = tmp_path_factory.mktemp("disp-js-run") / "checkout"
    root.mkdir(parents=True)
    node_modules = PROJECT_ROOT / "apps/webui/frontend/node_modules"
    if not node_modules.is_dir():
        pytest.skip("UNAVAILABLE: apps/webui/frontend/node_modules is missing")
    os.symlink(node_modules, root / "node_modules")
    (root / "package.json").write_text(json.dumps({"name": "disp-js", "private": True}), encoding="utf-8")
    tests = root / "tests"
    tests.mkdir()
    (tests / "disp_vitest.test.mjs").write_text(_JS_VITEST, encoding="utf-8")
    (tests / "disp_playwright.spec.ts").write_text(_JS_PLAYWRIGHT, encoding="utf-8")
    shutil.copy(PROJECT_ROOT / "reqs.json", root / "reqs.json")
    return root


@pytest.mark.requirement("SCRIPTS-14805")
def test_vitest_nested_skip_is_not_listed(js_checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a vitest TEST name is inside describe.skip [then] vitest list omits it and exit 2, [else stop]."""
    target = "tests/disp_vitest.test.mjs::test_nested_skip_vitest"
    with pytest.raises(SystemExit) as exc:
        disp._validated_target(js_checkout, "TEST", target)
    assert exc.value.code == disp.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "unknown vitest test name" in err or "skipped test:" in err
    assert target in err


@pytest.mark.requirement("SCRIPTS-14805")
def test_playwright_suite_skip_runs_skipped(js_checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a Playwright TEST sits under describe.skip [then] filtered run is skipped exit 2, [else stop]."""
    target = "tests/disp_playwright.spec.ts::test_nested_skip_playwright"
    with pytest.raises(SystemExit) as exc:
        disp._validated_target(js_checkout, "TEST", target)
    assert exc.value.code == disp.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "skipped test:" in err and target in err


@pytest.mark.requirement("SCRIPTS-14805")
def test_playwright_suite_fixme_runs_skipped(js_checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a Playwright TEST sits under describe.fixme [then] filtered run is skipped exit 2, [else stop]."""
    target = "tests/disp_playwright.spec.ts::test_nested_fixme_playwright"
    with pytest.raises(SystemExit) as exc:
        disp._validated_target(js_checkout, "TEST", target)
    assert exc.value.code == disp.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "skipped test:" in err and target in err


@pytest.mark.requirement("SCRIPTS-14805")
def test_unlisted_vitest_name_is_refused(js_checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] vitest list omits the TEST name [then] validation exits 2, [else stop]."""
    target = "tests/disp_vitest.test.mjs::no_such_test"
    with pytest.raises(SystemExit) as exc:
        disp._validated_target(js_checkout, "TEST", target)
    assert exc.value.code == disp.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "unknown vitest test name" in err and target in err


@pytest.mark.requirement("SCRIPTS-14805")
def test_passing_vitest_target_validates(js_checkout: Path) -> None:
    """[if] a vitest TEST runs and passes in a filtered run [then] validation accepts it, [else stop]."""
    target = "tests/disp_vitest.test.mjs::test_plain_vitest"
    assert disp._validated_target(js_checkout, "TEST", target) == target


@pytest.mark.requirement("SCRIPTS-14805")
def test_passing_playwright_target_validates(js_checkout: Path) -> None:
    """[if] a Playwright TEST runs and passes in a filtered run [then] validation accepts it, [else stop]."""
    target = "tests/disp_playwright.spec.ts::test_plain_playwright"
    assert disp._validated_target(js_checkout, "TEST", target) == target
