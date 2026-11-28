"""Validate TEST disposition targets by running them (REQHYG-03, #11334 pytest, #11335 JS)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

EXIT_UNAVAILABLE = 3
_NO_TESTS_COLLECTED = 5
_NONE_PR_RE = re.compile(r"(?i)none\s*\(PR\s*#\d+\)")
_SKIP_LINE = re.compile(
    r"^SKIPPED(?:\s+\[\d+\])?\s+(?P<loc>\S+?):\s*(?P<reason>.*)$",
    re.MULTILINE,
)
_COLLECT_PLUGIN = Path(__file__).with_name("pytest_disposition_collect.py")
_REPO_FRONTEND = Path(__file__).resolve().parents[1] / "apps" / "webui" / "frontend"
_VITEST_CFG = _REPO_FRONTEND / "scripts" / "vitest_disposition.config.mjs"
_PLAYWRIGHT_CFG = _REPO_FRONTEND / "scripts" / "playwright_disposition.config.ts"
_JS_REQUIREMENT_RE = re.compile(
    r"(?i)^[\s/*#]*requirement:\s*(none\s*\(PR\s*#\d+\)|\S+?)[.:,;]*(?:\*+/)?\s*$",
    re.MULTILINE,
)
_JS_INTENT_RE = re.compile(r"\[if\].*\[then\].*\[else stop\]", re.IGNORECASE)


def _pytest_target_file(target: str) -> str:
    return target.split("::", 1)[0]


def is_pytest_target(target: str) -> bool:
    file_part = _pytest_target_file(target)
    return file_part.endswith(".py") and "::" in target


def is_vitest_target(target: str) -> bool:
    file_part = _pytest_target_file(target)
    return file_part.endswith(".test.mjs") and "::" in target


def is_playwright_target(target: str) -> bool:
    file_part = _pytest_target_file(target)
    return file_part.endswith(".spec.ts") and "::" in target


def _skip_summary_matches(target: str, loc: str) -> bool:
    """`loc` is pytest's ``file:line`` summary locator for the skipped item."""
    file_part = _pytest_target_file(target)
    return loc == target or loc.startswith(file_part)


def _run_pytest_node(checkout: Path, target: str) -> tuple[str, str]:
    """Outcome of a real run: passed, skipped, failed, missing, unavailable."""
    test_file = _pytest_target_file(target)
    candidate = (checkout / test_file).resolve()
    if not candidate.is_relative_to(checkout.resolve()) or not candidate.is_file():
        return "missing", f"unknown pytest node id: {target} (collected in {checkout})"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            target,
            "-p",
            "no:randomly",
            "-rs",
            "-q",
        ],
        cwd=checkout,
        capture_output=True,
        text=True,
        check=False,
    )
    combined = f"{result.stdout}\n{result.stderr}"
    if result.returncode == _NO_TESTS_COLLECTED:
        return "missing", f"unknown pytest node id: {target} (collected in {checkout})"
    if result.returncode not in (0, 1):
        detail = (result.stderr or result.stdout).strip() or f"exit {result.returncode}"
        return "unavailable", detail
    passed = re.search(rf"^PASSED\s+{re.escape(target)}\b", combined, re.MULTILINE)
    for match in _SKIP_LINE.finditer(combined):
        if _skip_summary_matches(target, match.group("loc")):
            reason = match.group("reason").strip() or "skipped"
            return "skipped", reason
    if not passed and re.search(r"=\s*s+\s+\[100%\]", combined):
        return "skipped", "skipped"
    if result.returncode == 1:
        return "failed", (result.stdout or result.stderr).strip() or "pytest reported failures"
    return "passed", ""


def pytest_run_refusal(target: str, kind: str, detail: str) -> str:
    """Human refusal for a node a run did not execute or pass."""
    if kind == "skipped":
        return (
            f"skipped test: {target} was SKIPPED during the validation run ({detail}); "
            "cite a test that runs or use NOTE"
        )
    if kind == "missing":
        return detail
    if kind == "failed":
        return (
            f"failing test: {target} did not pass under pytest validation ({detail}); "
            "fix the test or cite one that passes"
        )
    return f"UNAVAILABLE: pytest validation for {target}: {detail}"


def _requirement_problem(
    target: str,
    marker_ids: tuple[str, ...],
    known: frozenset[str],
    has_intent: bool,
) -> str | None:
    def cites(rid: str) -> bool:
        return rid in known or bool(_NONE_PR_RE.fullmatch(rid))

    if not marker_ids:
        return (
            f"test carries no requirement marker: {target}; "
            'mark it @pytest.mark.requirement("<ID>") (REQHYG-02), or cite a marked test'
        )
    unknown = [i for i in marker_ids if not cites(i)]
    if unknown:
        return (
            f"test's requirement marker cites a token that is not an id in reqs.json: {target} "
            f"cites {', '.join(repr(i) for i in unknown)}; cite a registered id or use NOTE"
        )
    if not has_intent:
        return (
            f"test carries no `[if] ... [then] ..., [else stop]` intent line for its marker: "
            f"{target}; put it in the test's own docstring (REQHYG-03)"
        )
    return None


def _collect_marker_ids(checkout: Path, target: str) -> tuple[tuple[str, ...], bool]:
    """Requirement marker ids and intent docstring for `target` (collection metadata only)."""
    test_file = _pytest_target_file(target)
    with tempfile.TemporaryDirectory(prefix="reqhyg03-collect-") as tmp:
        out = Path(tmp) / "marks.json"
        shutil.copy(_COLLECT_PLUGIN, Path(tmp) / "pytest_disposition_collect.py")
        path = os.pathsep.join(p for p in (tmp, os.environ.get("PYTHONPATH", "")) if p)
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "--collect-only",
                "-q",
                "-p",
                "no:randomly",
                "-p",
                "pytest_disposition_collect",
                f"--rootdir={checkout}",
                test_file,
            ],
            cwd=checkout,
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "PYTHONPATH": path, "REQHYG03_MARKS_OUT": str(out), "REQHYG03_TARGET": target},
        )
        if proc.returncode not in (0, _NO_TESTS_COLLECTED) or not out.is_file():
            return (), False
        data = json.loads(out.read_text(encoding="utf-8"))
        if not data.get("found"):
            return (), False
        return tuple(data.get("ids", [])), bool(data.get("has_intent"))


def _js_split(target: str) -> tuple[str, str]:
    file_part, _, name = target.partition("::")
    return file_part, name


def _js_toolchain_ready() -> bool:
    return shutil.which("pnpm") is not None and (_REPO_FRONTEND / "node_modules").is_dir()


def _js_requirement_meta(src: str, test_name: str) -> tuple[tuple[str, ...], bool]:
    file_ids = [m.group(1) for m in _JS_REQUIREMENT_RE.finditer(src)]
    marker_ids = file_ids
    name_re = re.compile(
        rf"(?:^|\n)\s*(?:/\*[^*]*\*/\s*)*(?://[^\n]*\n\s*)*"
        rf"(?:test|it)\s*\(\s*['\"]{re.escape(test_name)}['\"]",
        re.MULTILINE,
    )
    match = name_re.search(src)
    has_intent = bool(_JS_INTENT_RE.search(src))
    if match:
        block = src[: match.start()]
        block_ids = [m.group(1) for m in _JS_REQUIREMENT_RE.finditer(block)]
        if block_ids:
            marker_ids = block_ids
        tail = src[match.start() : match.start() + 400]
        if _JS_INTENT_RE.search(tail):
            has_intent = True
    return tuple(marker_ids), has_intent


def js_run_refusal(target: str, kind: str, detail: str) -> str:
    if kind == "skipped":
        return (
            f"skipped test: {target} was SKIPPED during the validation run ({detail}); "
            "cite a test that runs or use NOTE"
        )
    if kind == "missing":
        return detail
    if kind == "failed":
        return (
            f"failing test: {target} did not pass under the validation run ({detail}); "
            "fix the test or cite one that passes"
        )
    return f"UNAVAILABLE: JS test validation for {target}: {detail}"


def _list_names_vitest(stdout: str, test_name: str) -> bool:
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("include:") or stripped.startswith("exclude:"):
            continue
        parts = [p.strip() for p in stripped.split(">")]
        if parts and parts[-1] == test_name:
            return True
    return False


def _list_names_playwright(stdout: str, test_name: str) -> bool:
    token = f"› {test_name}"
    return any(token in line for line in stdout.splitlines())


def _vitest_run_outcome(combined: str, exit_code: int) -> tuple[str, str]:
    lowered = combined.lower()
    if "no test files found" in lowered:
        return "missing", "vitest listed no runnable tests for the filter"
    passed = re.search(r"(\d+)\s+passed", lowered)
    skipped = re.search(r"(\d+)\s+skipped", lowered)
    if exit_code == 0 and passed and int(passed.group(1)) > 0:
        return "passed", ""
    if skipped and int(skipped.group(1)) > 0 and (not passed or int(passed.group(1)) == 0):
        return "skipped", "vitest reported skipped tests"
    if exit_code not in (0, 1):
        return "unavailable", combined.strip() or f"exit {exit_code}"
    if exit_code == 1 or "failed" in lowered:
        return "failed", combined.strip() or "vitest reported failures"
    return "missing", "vitest run did not execute a passing test"


def _playwright_run_outcome(combined: str, exit_code: int) -> tuple[str, str]:
    lowered = combined.lower()
    if "no tests found" in lowered:
        return "missing", "playwright listed no tests matching the filter"
    if re.search(r"\b(\d+)\s+skipped\b", combined) and not re.search(r"\b(\d+)\s+passed\b", combined):
        return "skipped", "playwright reported skipped tests"
    if exit_code == 0 and re.search(r"\b(\d+)\s+passed\b", combined):
        return "passed", ""
    if exit_code not in (0, 1):
        return "unavailable", combined.strip() or f"exit {exit_code}"
    if exit_code == 1 or "failed" in lowered or "error" in lowered:
        return "failed", combined.strip() or "playwright reported failures"
    if "skipped" in lowered:
        return "skipped", "playwright reported skipped tests"
    return "missing", "playwright run did not execute a passing test"


def _run_js_tool(
    frontend: Path,
    argv: list[str],
    *,
    env_extra: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    pnpm_exe = shutil.which("pnpm")
    if pnpm_exe is None:
        raise FileNotFoundError("pnpm is not on PATH")
    env = {**os.environ, **env_extra}
    return subprocess.run(
        [pnpm_exe, "exec", *argv],
        cwd=frontend,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def _run_vitest_node(checkout: Path, target: str) -> tuple[str, str]:
    test_file, name = _js_split(target)
    candidate = (checkout / test_file).resolve()
    if not candidate.is_relative_to(checkout.resolve()) or not candidate.is_file():
        return "missing", f"unknown vitest test: {target} (read in {checkout})"
    if not _js_toolchain_ready() or not _VITEST_CFG.is_file():
        return "unavailable", "frontend toolchain or node_modules is missing"
    env_extra = {"REQHYG03_VITEST_FILE": str(candidate)}
    cfg = str(_VITEST_CFG)
    listed = _run_js_tool(_REPO_FRONTEND, ["vitest", "list", "-c", cfg], env_extra=env_extra)
    combined_list = f"{listed.stdout}\n{listed.stderr}"
    if listed.returncode not in (0, 1):
        return "unavailable", combined_list.strip() or f"vitest list exit {listed.returncode}"
    if not _list_names_vitest(combined_list, name):
        return (
            "missing",
            f"unknown vitest test name: {target} (not listed by `vitest list` in {checkout})",
        )
    ran = _run_js_tool(_REPO_FRONTEND, ["vitest", "run", "-c", cfg, "-t", name], env_extra=env_extra)
    combined_run = f"{ran.stdout}\n{ran.stderr}"
    return _vitest_run_outcome(combined_run, ran.returncode)


def _run_playwright_node(checkout: Path, target: str) -> tuple[str, str]:
    test_file, name = _js_split(target)
    candidate = (checkout / test_file).resolve()
    if not candidate.is_relative_to(checkout.resolve()) or not candidate.is_file():
        return "missing", f"unknown Playwright test: {target} (read in {checkout})"
    if not _js_toolchain_ready() or not _PLAYWRIGHT_CFG.is_file():
        return "unavailable", "frontend toolchain or node_modules is missing"
    env_extra = {"REQHYG03_PLAYWRIGHT_FILE": str(candidate)}
    cfg = str(_PLAYWRIGHT_CFG)
    listed = _run_js_tool(_REPO_FRONTEND, ["playwright", "test", "--config", cfg, "--list"], env_extra=env_extra)
    combined_list = f"{listed.stdout}\n{listed.stderr}"
    if listed.returncode not in (0, 1):
        return "unavailable", combined_list.strip() or f"playwright list exit {listed.returncode}"
    if not _list_names_playwright(combined_list, name):
        return (
            "missing",
            f"unknown Playwright test name: {target} (not listed by `playwright test --list` in {checkout})",
        )
    ran = _run_js_tool(_REPO_FRONTEND, ["playwright", "test", "--config", cfg, "-g", name], env_extra=env_extra)
    combined_run = f"{ran.stdout}\n{ran.stderr}"
    return _playwright_run_outcome(combined_run, ran.returncode)


def _js_test_problem(checkout: Path, target: str, known: Callable[[], frozenset[str]]) -> str | None:
    test_file, _ = _js_split(target)
    src = (checkout / test_file).read_text(encoding="utf-8")
    runner = _run_vitest_node if is_vitest_target(target) else _run_playwright_node
    kind, detail = runner(checkout, target)
    if kind == "unavailable":
        print(js_run_refusal(target, kind, detail), file=sys.stderr)
        sys.exit(EXIT_UNAVAILABLE)
    if kind != "passed":
        return js_run_refusal(target, kind, detail)
    marker_ids, has_intent = _js_requirement_meta(src, _js_split(target)[1])
    return _requirement_problem(target, marker_ids, known(), has_intent)


def target_test_problem(checkout: Path, target: str, known: Callable[[], frozenset[str]]) -> str | None:
    """Why a TEST target is not a real, requirement-marked test a run executes, else None."""
    if is_vitest_target(target) or is_playwright_target(target):
        return _js_test_problem(checkout, target, known)
    if not is_pytest_target(target):
        return f"unknown test target: {target} (expected path.py::node, path.test.mjs::name, or path.spec.ts::name)"
    kind, detail = _run_pytest_node(checkout, target)
    if kind == "unavailable":
        print(pytest_run_refusal(target, kind, detail), file=sys.stderr)
        sys.exit(EXIT_UNAVAILABLE)
    if kind != "passed":
        return pytest_run_refusal(target, kind, detail)
    marker_ids, has_intent = _collect_marker_ids(checkout, target)
    return _requirement_problem(target, marker_ids, known(), has_intent)


def collect_only_lists_node(checkout: Path, target: str) -> bool:
    """Whether ``pytest --collect-only`` would list `target` (not proof it runs)."""
    test_file = _pytest_target_file(target)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "no:randomly",
            test_file,
        ],
        cwd=checkout,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in (0, _NO_TESTS_COLLECTED):
        return False
    nodes = {line.strip() for line in result.stdout.splitlines() if "::" in line}
    return target in nodes or any(n.startswith(target + "[") for n in nodes)
