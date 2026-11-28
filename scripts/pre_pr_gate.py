"""Fast, scoped pre-PR gate: the commands a build factory runs before it opens a PR.

The repository owns these commands; the factory only calls them (OPS-44, and
private-path-redacted). IDD's SSSF quality phase
reads `[tool.sssf.quality]` in pyproject.toml, runs one block per call and reads the
exit code. GitHub CI stays the authoritative gate. This is the cheap catch
that runs first, on the files the change touched, in well under five minutes.

Blocks, each scoped to the change (committed, staged, unstaged and untracked files since the
merge base with `--base`, minus the factory scaffolding stamped into the worktree):

    lint       pinned ruff (ops/quality/requirements.txt) on changed Python files; FAIL only
               on a rule whose count rose against the merge base, the same delta the
               quality ratchet scores, so pre-existing debt in a touched file is not the
               builder's to fix.
    typecheck  svelte-check and the React tsc (the two halves of `pnpm run check`), concurrently
               and incrementally, when a frontend file changed. A fresh worktree starts from the
               build info the last clean run on this host published, so only files whose content
               differs, and what depends on their types, are checked again.
    build      the frontend production build (`pnpm run build`), not minified, when a frontend
               file changed.
    test       the change-scoped pytest modules CI's selector picks, fitted to CI's cap
               (scripts/pre_pr_selection.py; it names every set it leaves to CI), plus the
               frontend unit files CI's selector reaches from the changed frontend files
               (scripts/ci_frontend_unit_selection.py), capped. Never the full suite. A selection that cannot
               be computed is FAIL, never an empty run.

Exit codes: 0 PASS, 1 FAIL, 3 UNMEASURED. UNMEASURED covers a block with nothing to check in
this change, a selection of zero tests, and a tool that ran but could not produce a verdict. It is never a pass: a gate that selected nothing says so.

Usage:
    uv run --extra dev python -m scripts.pre_pr_gate test [--base origin/main]

Requirements (statuses: ? todo, done, done+ran, done+ran+tests):
  - done+ran+tests: changed-file scope includes uncommitted and untracked work, excludes adws/.
      [if] the builder's edit is uncommitted [then] it is in scope [then ⛔️]
      [if] an untracked new file exists [then] it is in scope [then ⛔️]
      [if] only factory scaffolding under adws/ is untracked [then] nothing is in scope [then ⛔️]
  - done+ran+tests: zero selection never passes.
      [if] no test module reaches the change [then] exit 3 and say 0 tests selected [then ⛔️]
      [if] every selected test is skipped [then] exit 3, not 0 [then ⛔️]
      [if] a block has nothing to check [then] exit 3 naming why [then ⛔️]
  - done+ran+tests: the test block runs CI's change-scoped selection (issue #16876).
      [if] the selector cannot answer [then] exit 1 naming why, pytest never starts [then ⛔️]
      [if] the change adds a .py file under apps/ or scripts/ [then] both registry guards are selected [then ⛔️]
      [if] the log does not name every selected module [then] fail [then ⛔️]
  - done+ran+tests: typecheck is incremental across worktrees (issue #16876).
      [if] build info published under another lockfile is reused [then] fail [then ⛔️]
      [if] a type error in either half [then] exit 1 [then ⛔️]
      [if] a seeded run misses an error a cold run finds [then] fail [then ⛔️]
  - done+ran+tests: lint scores the delta, not the debt.
      [if] a touched file already had violations and gained none [then] PASS [then ⛔️]
      [if] a rule count rises in a changed file [then] FAIL naming the new finding [then ⛔️]
      [if] ruff output cannot be parsed [then] exit 3 [then ⛔️]
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from scripts.ci_frontend_unit_selection import reverse_graph
from scripts.ci_frontend_unit_selection import select as select_frontend_units

GATE_STARTED = time.monotonic()
REPO = Path(__file__).resolve().parents[1]
# Self-hosted runner fixture root (ci/runner-toolset.yml item 10).
_CI_FIXTURE_HOST = Path("/opt/mdt-fixtures")

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_UNMEASURED = 3

Status = Literal["PASS", "FAIL", "UNMEASURED"]
EXIT_OF: dict[Status, int] = {"PASS": EXIT_PASS, "FAIL": EXIT_FAIL, "UNMEASURED": EXIT_UNMEASURED}


class CFG:
    BASE = "origin/main"
    #: Stamped into every IDD worktree by the SSSF installer, untracked, not repository source.
    FACTORY_SCAFFOLD_PREFIXES = ("adws/",)
    FRONTEND = "apps/webui/frontend"
    FRONTEND_UNIT_TEST = re.compile(r"^apps/webui/frontend/tests/unit/(slow/)?[^/]+\.test\.mjs$")
    RUFF_REQUIREMENTS = "ops/quality/requirements.txt"
    #: Unit test files per lane run. CI's whole suite is about 0.72 s a file on a loaded agentbox
    #: (24 min, 2,003 files), so this is about 3 minutes of the block's 960 s.
    FRONTEND_UNIT_CAP = 250
    #: Seconds kept back from the factory's limit on the test block, so the gate itself reports
    #: which tests were still running instead of the factory killing it with no names.
    TEST_BLOCK_MARGIN_SECONDS = 45
    PYTEST_WORKERS = "4"
    PYTEST_TIMEOUT_SECONDS = "120"
    #: The pytest environment CI builds (ci.yml "Provision isolated Python test environment"),
    #: so a pre-PR red is a red CI would also see. `uv sync --extra dev` is NOT that
    #: environment: measured Sat 26 Sep 2026 on nucbox, 6 affected tests failed on a clean
    #: main under it and passed under this. Since issue #4252 CI fills it by an exact sync
    #: from the hash-pinned lock, which also carries modal and the observability extra.
    CI_PYTHON = "3.11"
    CI_LOCK = "pylock.ci.toml"
    #: What a published typecheck state is valid for; any change starts cold. tsc itself rechecks
    #: every source and declaration file by content hash, so these only cover the tools.
    TYPECHECK_KEY_FILES = ("pnpm-lock.yaml", "svelte.config.js", "tsconfig.json", "tsconfig.react.json")
    #: A change more files than this read, directly or not, does not replace the published state:
    #: undoing its hub edit would recheck them all in the next worktree (hub 1833, leaf 179 files).
    TYPECHECK_SEED_MAX_READERS = 400
    TYPECHECK_CACHE_VARIABLE = "ODJ_PRE_PR_TYPECHECK_CACHE"


@dataclass(frozen=True)
class Verdict:
    status: Status
    reason: str


# ----- change scope ------------------------------------------------------------


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout


def changed_paths(merge_base: str) -> list[str]:
    """Every path the change touches since the merge base, including uncommitted work.

    An IDD builder's edits are uncommitted while this runs, so `merge-base..HEAD` alone would
    see nothing. `git diff <merge-base>` compares the WORKING TREE, and `ls-files --others`
    adds new files git has not been told about. `--no-renames` lists a rename's old path too.
    """
    return _since_merge_base(merge_base)


def added_paths(merge_base: str) -> list[str]:
    """The paths among `changed_paths` the change adds: new tracked files and untracked ones.

    `--no-renames` reports a rename as a delete plus an add, so a renamed module counts as added.
    """
    return _since_merge_base(merge_base, "--diff-filter=A")


def _since_merge_base(merge_base: str, *filters: str) -> list[str]:
    tracked = _git("diff", "--name-only", "--no-renames", *filters, merge_base).splitlines()
    untracked = _git("ls-files", "--others", "--exclude-standard").splitlines()
    return sorted(
        {p for p in tracked + untracked if p and not p.startswith(CFG.FACTORY_SCAFFOLD_PREFIXES)}
    )


def _existing(paths: list[str]) -> list[str]:
    return [p for p in paths if (REPO / p).is_file()]


def _python(paths: list[str]) -> list[str]:
    return [p for p in paths if p.endswith(".py")]


def _frontend(paths: list[str]) -> list[str]:
    return [p for p in paths if p.startswith(CFG.FRONTEND + "/")]


def _run(
    argv: list[str], cwd: Path | None = None, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run a tool with its output visible to the caller; the verdict reads it, never a guess."""
    return subprocess.run(
        argv, cwd=cwd or REPO, input=stdin, capture_output=True, text=True, check=False
    )


def _echo(completed: subprocess.CompletedProcess[str]) -> None:
    sys.stdout.write(completed.stdout)
    sys.stdout.write(completed.stderr)


def _bootstrap_ci_test_env() -> None:
    """Mirror ci.yml's job env: no live rekordbox stick unless one is named."""
    if not os.environ.get("MDT_USB_STICK_ROOT"):
        os.environ.setdefault("MDT_ALLOW_MISSING_USB_STICK", "1")


def _bootstrap_mux_fixture_host() -> None:
    """Use the provisioned CI fixture host when IDD does not load runner ``.env``."""
    if os.environ.get("MUX_FIXTURE_HOST"):
        return
    if _CI_FIXTURE_HOST.is_dir():
        os.environ["MUX_FIXTURE_HOST"] = str(_CI_FIXTURE_HOST)


# ----- lint ----------------------------------------------------------------------


class Lint:
    @staticmethod
    def _ruff(paths: list[str], stdin: str | None = None) -> list[dict] | None:
        """Pinned ruff findings as JSON, or None when ruff could not produce any."""
        argv = [
            "uv",
            "run",
            "--no-project",
            "--quiet",
            "--with-requirements",
            CFG.RUFF_REQUIREMENTS,
            "ruff",
            "check",
            "--output-format",
            "json",
            "--no-cache",
            "--exit-zero",
        ]
        argv += ["--stdin-filename", paths[0], "-"] if stdin is not None else paths
        completed = _run(argv, stdin=stdin)
        try:
            findings = json.loads(completed.stdout) if completed.returncode == 0 else None
        except json.JSONDecodeError:
            findings = None
        if findings is None:
            _echo(completed)
        return findings

    @staticmethod
    def _key(finding: dict) -> tuple[str, str]:
        """(repo-relative path, rule code): ruff reports absolute paths, even for stdin."""
        path = Path(finding["filename"]).resolve()
        return str(path.relative_to(REPO.resolve())), finding.get("code") or "UNKNOWN"

    @staticmethod
    def run(changed: list[str], merge_base: str) -> Verdict:
        files = _existing(_python(changed))
        if not files:
            return Verdict("UNMEASURED", "N/A: no changed Python file to lint")
        head = Lint._ruff(files)
        if head is None:
            return Verdict("UNMEASURED", "ruff produced no parseable findings at HEAD")
        base: collections.Counter[tuple[str, str]] = collections.Counter()
        for path in files:
            shown = _run(["git", "show", f"{merge_base}:{path}"])
            if shown.returncode != 0:
                continue  # new file: nothing at the base, so its base count is zero
            findings = Lint._ruff([path], stdin=shown.stdout)
            if findings is None:
                return Verdict(
                    "UNMEASURED", f"ruff produced no parseable findings for {path} at base"
                )
            base.update(Lint._key(f) for f in findings)
        now = collections.Counter(Lint._key(f) for f in head)
        risen = sorted(key for key, n in now.items() if n > base[key])
        for finding in head:
            if Lint._key(finding) in risen:
                where = finding["location"]
                print(
                    f"{Lint._key(finding)[0]}:{where['row']}:{where['column']}: "
                    f"{finding.get('code')} {finding['message']}"
                )
        if risen:
            summary = ", ".join(f"{p} {c} {base[(p, c)]}->{now[(p, c)]}" for p, c in risen)
            return Verdict("FAIL", f"new ruff violations in changed files: {summary}")
        return Verdict(
            "PASS",
            f"ruff on {len(files)} changed Python file(s): no rule count rose "
            f"(head {sum(now.values())}, base {sum(base.values())})",
        )


# ----- frontend ------------------------------------------------------------------


#: `pnpm run check` is these four commands in sequence, with svelte-check not incremental
#: (private-path-redacted pins it). Here the last two run together.
BIN = "node_modules/.bin"
TYPECHECK_PREPARE = (
    ("pnpm", "run", "ensure:worktree-node-modules"),
    (f"{BIN}/svelte-kit", "sync"),
)
SVELTE_CHECK = (f"{BIN}/svelte-check", "--tsconfig", "./tsconfig.json", "--incremental", "--output", "human")
REACT_CHECK = (f"{BIN}/tsc", "-p", "tsconfig.react.json")


#: `pnpm run build` without its terser pass, which is 72% of the CPU (133 s against 37 s, Wed 25
#: Nov 2026) and reads only text the bundler already accepted. CI builds the minified bundle.
BUILD_PREPARE = (("pnpm", "run", "ensure:worktree-node-modules"),)
BUILD = (f"{BIN}/vite", "build", "--minify=false")
BUILD_OUTPUT = ("build", ".svelte-kit/output")


#: CI's own runner for a list of unit test files.
UNIT_FILES = ("pnpm", "test:unit:files")


class Front:
    @staticmethod
    def root() -> Path:
        return REPO / CFG.FRONTEND

    @staticmethod
    def install() -> Verdict | None:
        """node_modules for this worktree, from the local store; None when ready."""
        completed = _run(
            ["pnpm", "install", "--frozen-lockfile", "--prefer-offline", "--reporter=silent"],
            cwd=Front.root(),
        )
        if completed.returncode != 0:
            _echo(completed)
            return Verdict(
                "UNMEASURED", f"pnpm install exited {completed.returncode}; frontend not measurable"
            )
        return None

    @staticmethod
    def typecheck(changed: list[str]) -> Verdict:
        if not _frontend(changed):
            return Verdict("UNMEASURED", "N/A: no changed frontend file to typecheck")
        if (blocked := Front.install()) is not None:
            return blocked
        for prepare in TYPECHECK_PREPARE:
            completed = _run(list(prepare), cwd=Front.root())
            if completed.returncode != 0:
                _echo(completed)
                return Verdict("UNMEASURED", f"`{' '.join(prepare)}` exited {completed.returncode}")
        halves = (
            TypecheckHalf("svelte", SVELTE_CHECK, ".svelte-kit/.svelte-check", "tsbuildinfo.json", Front.read_svelte_check),
            TypecheckHalf("react", REACT_CHECK, "node_modules/.cache/tsc-react.tsbuildinfo", "", Front.read_tsc),
        )
        cache = typecheck_cache(Front.root())
        for half in halves:
            print(f"# typecheck {half.name}: {half.restore(Front.root(), cache)}")
        sys.stdout.flush()
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(halves)) as pool:
            return combine(list(pool.map(lambda half: half.run(Front.root(), cache, changed), halves)))

    @staticmethod
    def read_tsc(returncode: int, output: str) -> Verdict:
        """tsc prints nothing on success, so PASS is exit 0 alone; FAIL needs a named diagnostic."""
        errors = len(re.findall(r"\berror TS\d+:", output))
        if errors:
            return Verdict("FAIL", f"React tsc found {errors} error(s)")
        if returncode != 0:
            return Verdict("UNMEASURED", f"React tsc exited {returncode} without a diagnostic")
        return Verdict("PASS", "React tsc found 0 errors")

    @staticmethod
    def read_svelte_check(returncode: int, output: str) -> Verdict:
        """PASS needs the "found 0 errors" summary AND exit 0; a missing summary is no verdict."""
        found = re.search(r"svelte-check found (\d+) errors?", output)
        if found is None:
            return Verdict("UNMEASURED", f"svelte-check printed no summary (exit {returncode})")
        errors = int(found.group(1))
        if errors:
            return Verdict("FAIL", f"svelte-check found {errors} error(s)")
        if returncode != 0:
            return Verdict("UNMEASURED", f"svelte-check reported 0 errors but exited {returncode}")
        return Verdict("PASS", "svelte-check found 0 errors")

    @staticmethod
    def build(changed: list[str]) -> Verdict:
        if not _frontend(changed):
            return Verdict("UNMEASURED", "N/A: no changed frontend file to build")
        if (blocked := Front.install()) is not None:
            return blocked
        for prepare in BUILD_PREPARE:
            completed = _run(list(prepare), cwd=Front.root())
            if completed.returncode != 0:
                _echo(completed)
                return Verdict("UNMEASURED", f"`{' '.join(prepare)}` exited {completed.returncode}")
        completed = _run(list(BUILD), cwd=Front.root())
        _echo(completed)
        if completed.returncode != 0:
            return Verdict("FAIL", f"frontend build exited {completed.returncode}")
        if not (Front.root() / "build" / "index.html").is_file():
            return Verdict("UNMEASURED", "frontend build exited 0 but wrote no build/index.html")
        # Not minified, so not the artifact the bundle budget tests measure when one is on disk.
        for output in BUILD_OUTPUT:
            shutil.rmtree(Front.root() / output)
        return Verdict("PASS", "frontend build wrote build/index.html")

    @staticmethod
    def unit_tests(files: list[str]) -> Verdict:
        if (blocked := Front.install()) is not None:
            return blocked
        relative = [str(Path(f).relative_to(CFG.FRONTEND)) for f in files]
        completed = _run([*UNIT_FILES, *relative], cwd=Front.root())
        _echo(completed)
        return Front.read_node_tap(completed.returncode, completed.stdout, len(files))

    @staticmethod
    def select_units(changed: list[str]) -> UnitSelection | Verdict:
        """The unit test files CI's frontend selector picks, nearest the change first up to the cap.

        Only frontend paths are asked about, so a Python-only change runs none; CI boots the
        real daemon for those. A selector that raises is FAIL, never an empty selection.
        """
        frontend = _frontend(changed)
        if not frontend:
            return UnitSelection((), 0, "no frontend file changed")
        try:
            picked = select_frontend_units(Front.root(), frontend)
            readers = reverse_graph(Front.root().resolve())
        except (OSError, RuntimeError, ValueError) as error:
            return Verdict("FAIL", f"the frontend unit selection could not be computed: {error!r}")
        direct = {reader for path in frontend for reader in readers.get((REPO / path).resolve(), ())}
        own = set(_existing([p for p in changed if CFG.FRONTEND_UNIT_TEST.match(p)]))
        chosen = own | {f"{CFG.FRONTEND}/{test}" for test in picked.tests}
        ranked = sorted(chosen, key=lambda p: (p not in own, (REPO / p).resolve() not in direct, p))
        kept = tuple(ranked[: CFG.FRONTEND_UNIT_CAP])
        return UnitSelection(kept, len(ranked) - len(kept), f"mode={picked.mode}: {picked.reason}")

    @staticmethod
    def read_node_tap(returncode: int, stdout: str, files: int) -> Verdict:
        """A verdict from the node test runner's TAP tally; no tally, or 0 passed, is none."""
        tally = {k: int(v) for k, v in re.findall(r"^# (pass|fail) (\d+)$", stdout, re.MULTILINE)}
        if "pass" not in tally or "fail" not in tally:
            return Verdict(
                "UNMEASURED",
                f"the node test runner printed no TAP pass/fail tally (exit {returncode})",
            )
        if tally["fail"] or returncode != 0:
            ran = tally["pass"] + tally["fail"]
            return Verdict(
                "FAIL", f"frontend unit: {tally['fail']} of {ran} test(s) failed in {files} file(s)"
            )
        if not tally["pass"]:
            return Verdict("UNMEASURED", f"frontend unit: 0 passed in {files} file(s)")
        return Verdict("PASS", f"frontend unit: {tally['pass']} passed in {files} file(s)")


@dataclass(frozen=True)
class UnitSelection:
    files: tuple[str, ...]
    left_to_ci: int
    reason: str


def typecheck_cache(frontend: Path) -> Path:
    """Where this host keeps build info for this toolchain (CFG.TYPECHECK_KEY_FILES)."""
    home = os.environ.get(CFG.TYPECHECK_CACHE_VARIABLE)
    base = Path(home) if home else Path.home() / ".cache" / "odj-pre-pr-gate" / "typecheck"
    digest = hashlib.sha256()
    for name in CFG.TYPECHECK_KEY_FILES:
        digest.update(name.encode() + b"\0" + (frontend / name).read_bytes() + b"\0")
    return base / digest.hexdigest()[:16]


@dataclass(frozen=True)
class TypecheckHalf:
    """One half of `pnpm run check`, and the build info it carries from one lane worktree to the next.

    Build info is a speed cache, never a verdict: the checkers re-hash every file against it, so
    a stale copy costs a longer check, not a missed error. Only a clean half publishes, each on
    its own, so one half killed at the block's deadline does not cost the other its state.
    """

    name: str
    argv: tuple[str, ...]
    state: str
    #: The file inside `state` the checker writes last; empty when `state` is itself that file.
    marker: str
    read: Callable[[int, str], Verdict]

    def current(self, cache: Path) -> Path:
        return cache / f"{self.name}-current.txt"

    def published_state(self, cache: Path) -> Path:
        holder = self.current(cache).read_text(encoding="utf-8").strip()
        if not re.fullmatch(re.escape(self.name) + r"-state-[A-Za-z0-9_-]+", holder):
            raise ValueError("invalid cache holder basename")
        return self.complete_state(cache / holder / "state")

    def complete_state(self, state: Path) -> Path:
        if not (state / self.marker).is_file():
            raise FileNotFoundError("cache state is incomplete or missing")
        return state

    def run(self, frontend: Path, cache: Path, changed: list[str]) -> Verdict:
        completed = _run(list(self.argv), cwd=frontend)
        _echo(completed)
        verdict = self.read(completed.returncode, completed.stdout + completed.stderr)
        if verdict.status == "PASS":
            try:
                if not self.current(cache).exists() or is_seed_worthy(frontend, changed):
                    self.publish(frontend, cache)
            except OSError as error:
                print(f"# typecheck {self.name}: cache publication unavailable: {error}")
        return verdict

    def restore(self, frontend: Path, cache: Path) -> str:
        """Read one regular pointer and seed unfinished state; optional I/O failures run cold."""
        target = frontend / self.state
        copying = False
        try:
            if (target / self.marker).is_file():
                return "incremental on this worktree's own earlier run"
            if target.is_dir():
                shutil.rmtree(target)  # a killed run: the marker is written last
            # Read once: replacing the pointer during the copy cannot change this source.
            source = self.published_state(cache)
            copying = True
            _copy(source, target)
            self.complete_state(target)
        except (OSError, UnicodeError, ValueError) as error:
            if copying:
                try:
                    (target / self.marker).unlink(missing_ok=True)
                    if target.is_dir():
                        shutil.rmtree(target)
                except OSError as cleanup_error:
                    print(f"# typecheck {self.name}: partial cache cleanup unavailable: {cleanup_error}")
            return f"cold, cache unavailable: {error}"
        return f"seeded from {source}"

    def publish(self, frontend: Path, cache: Path) -> None:
        """Atomically replace a regular pointer, retaining two older states for readers."""
        cache.mkdir(parents=True, exist_ok=True)
        holder = Path(tempfile.mkdtemp(prefix=f"{self.name}-state-", dir=cache))
        pointer = cache / f"{holder.name}.txt"
        published = False
        try:
            _copy(frontend / self.state, holder / "state")
            self.complete_state(holder / "state")
            with pointer.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(holder.name + "\n")
            pointer.replace(self.current(cache))
            published = True
            states = sorted(
                (path for path in cache.glob(f"{self.name}-state-*/") if path != holder),
                key=lambda path: path.stat().st_mtime,
            )
            for old in states[:-2]:
                shutil.rmtree(old)
        finally:
            try:
                pointer.unlink(missing_ok=True)
                if not published:
                    shutil.rmtree(holder)
            except OSError as error:
                print(f"# typecheck {self.name}: cache cleanup unavailable: {error}")


def is_seed_worthy(frontend: Path, changed: list[str]) -> bool:
    """Whether few enough files read this change for its state to be a good start elsewhere."""
    readers = reverse_graph(frontend.resolve())
    queue = [(frontend / path.removeprefix(CFG.FRONTEND + "/")).resolve() for path in _frontend(changed)]
    reached: set[Path] = set()
    while queue:
        node = queue.pop()
        if node not in reached:
            reached.add(node)
            queue.extend(readers.get(node, ()))
    return len(reached) <= CFG.TYPECHECK_SEED_MAX_READERS


def _copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, target)
    else:
        shutil.copy2(source, target)


# ----- test ----------------------------------------------------------------------


class Tests:
    @staticmethod
    def venv_python(platform: str | None = None) -> Path:
        layout = ("Scripts", "python.exe") if (platform or os.name) == "nt" else ("bin", "python")
        return REPO.joinpath(".venv", *layout)

    @staticmethod
    def provision_argv() -> list[str]:
        """The exact command ci.yml runs to build its pytest environment."""
        return ["scripts/ci_venv.sh", CFG.CI_PYTHON, "--lock", CFG.CI_LOCK]

    @staticmethod
    def provision() -> Verdict | None:
        """Build CI's pytest environment in this worktree's .venv; None when ready."""
        argv = Tests.provision_argv()
        completed = _run(argv)
        if completed.returncode != 0:
            _echo(completed)
            return Verdict(
                "UNMEASURED",
                f"`{' '.join(argv)}` exited {completed.returncode}; no pytest environment",
            )
        return None

    @staticmethod
    def pytest(selection: list[str]) -> Verdict:
        _bootstrap_mux_fixture_host()
        _bootstrap_ci_test_env()
        argv = [
            str(Tests.venv_python()),
            "-m",
            "pytest",
            "-v",
            "-p",
            "no:cacheprovider",
            "--timeout",
            CFG.PYTEST_TIMEOUT_SECONDS,
        ]
        if len(selection) > 1:
            argv += ["-n", CFG.PYTEST_WORKERS, "--dist", "loadfile"]
        left = Tests.seconds_left()
        with tempfile.TemporaryFile(mode="w+") as log:
            child = subprocess.Popen(
                [*argv, *selection], cwd=REPO, stdout=log, stderr=subprocess.STDOUT,
                text=True, start_new_session=True,
            )  # fmt: skip
            try:
                returncode: int | None = child.wait(timeout=left)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, 9)
                child.wait()
                returncode = None
            log.seek(0)
            output = log.read()
        sys.stdout.write("".join(Tests.quiet_lines(output)))
        if returncode is None:
            return Tests.read_unfinished(output, selection, left)
        return Tests.read_pytest(returncode, output, len(selection))

    @staticmethod
    def seconds_left() -> float:
        """What the factory's limit on the test block leaves, less the margin, from the gate's start."""
        declared = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
        limit = declared["tool"]["sssf"]["quality"]["blocks"]["test"]["timeout_seconds"]
        return limit - CFG.TEST_BLOCK_MARGIN_SECONDS - (time.monotonic() - GATE_STARTED)

    @staticmethod
    def quiet_lines(output: str) -> list[str]:
        """The verbose log without its one-line passes and skips; failures and the summary stay."""
        return [line for line in output.splitlines(keepends=True) if not re.search(r" (PASSED|SKIPPED) ", line)]

    @staticmethod
    def read_unfinished(output: str, selection: list[str], seconds: float) -> Verdict:
        """FAIL naming what had failed (a per-test timeout too) and the modules that never finished."""
        failed = sorted(set(re.findall(r"\b(?:FAILED|ERROR) (\S+::\S+)", output)))
        reported = set(re.findall(r"\b(?:PASSED|FAILED|SKIPPED|ERROR|XFAIL|XPASS) ([^\s:]+)::", output))
        unfinished = [module for module in selection if module not in reported]
        return Verdict(
            "FAIL",
            f"pytest did not finish within {seconds:.0f}s, the block's limit less its margin; "
            f"{len(failed)} test(s) failed or timed out: {' '.join(failed) or '-'}; "
            f"{len(unfinished)} module(s) reported nothing: {' '.join(unfinished) or '-'}",
        )

    @staticmethod
    def read_pytest(returncode: int, stdout: str, modules: int) -> Verdict:
        """A verdict from pytest's own exit code and summary line, never from either alone."""
        summary = (stdout.strip().splitlines() or [""])[-1].strip("= ")
        counts = {k: int(v) for v, k in re.findall(r"(\d+) (passed|failed|errors?)\b", summary)}
        if returncode == 1 or counts.get("failed") or counts.get("error") or counts.get("errors"):
            return Verdict("FAIL", f"pytest: {summary}")
        if returncode == 5:
            return Verdict("UNMEASURED", "pytest collected 0 tests from the affected selection")
        if returncode != 0:
            return Verdict("UNMEASURED", f"pytest exited {returncode} without a verdict")
        if not counts.get("passed"):
            return Verdict("UNMEASURED", f"pytest: 0 passed ({summary})")
        return Verdict("PASS", f"pytest: {summary} across {modules} affected module(s)")

    @staticmethod
    def select(changed: list[str], added: list[str], merge_base: str) -> dict | Verdict:
        """CI's change-scoped selection (scripts/pre_pr_selection.py), or the FAIL that says why not."""
        argv = [str(Tests.venv_python()), "-m", "scripts.pre_pr_selection", "--base", merge_base]
        completed = _run(argv, stdin=json.dumps({"changed": changed, "added": added}))
        sys.stderr.write(completed.stderr)
        try:
            selected = json.loads(completed.stdout) if completed.returncode == 0 else None
        except json.JSONDecodeError:
            selected = None
        if not isinstance(selected, dict):
            last = (completed.stderr.strip().splitlines() or ["no output"])[-1]
            return Verdict("FAIL", f"the test selection could not be computed (exit {completed.returncode}): {last}")
        return selected

    @staticmethod
    def report(selected: dict, units: UnitSelection) -> None:
        """The log names every module it runs and counts every set it leaves to CI."""
        print(
            f"# selected: {len(selected['selected_modules'])} pytest module(s), {len(units.files)} frontend unit; "
            f"{selected['planned_seconds']:.0f}s planned, {len(selected['unpriced'])} unrecorded at CI's price"
        )
        for module in [*selected["selected_modules"], *units.files]:
            print(f"#   run {module}")
        print(
            f"# left to CI: {len(selected['guards_left_to_ci'])} whole-tree guard(s), "
            f"{len(selected['weak_left_to_ci'])} weakly linked, {len(selected['dropped_by_cap'])} past the cap, "
            f"{units.left_to_ci} frontend unit file(s) past the cap"
        )
        print(f"# frontend unit: {units.reason}")
        if selected["not_narrowed"]:
            print(f"# CI cannot narrow this change: {selected['not_narrowed']}")

    @staticmethod
    def run(changed: list[str], added: list[str], merge_base: str) -> Verdict:
        if (blocked := Tests.provision()) is not None:
            return blocked
        selected = Tests.select(changed, added, merge_base)
        if isinstance(selected, Verdict):
            return selected
        units = Front.select_units(changed)
        if isinstance(units, Verdict):
            return units
        Tests.report(selected, units)
        if not selected["selected_modules"] and not units.files:
            return Verdict("UNMEASURED", f"{selected['empty_reason']}; frontend unit: {units.reason}")
        verdicts = []
        if selected["selected_modules"]:
            verdicts.append(Tests.pytest(selected["selected_modules"]))
        if units.files:
            verdicts.append(Front.unit_tests(list(units.files)))
        return combine(verdicts)


def combine(verdicts: list[Verdict]) -> Verdict:
    """FAIL beats UNMEASURED beats PASS: a part that did not run is not carried by one that did."""
    reason = "; ".join(v.reason for v in verdicts)
    for status in ("FAIL", "UNMEASURED"):
        if any(v.status == status for v in verdicts):
            return Verdict(status, reason)
    return Verdict("PASS", reason)


# ----- entry point ---------------------------------------------------------------

BLOCKS: dict[str, Callable[[list[str], str], Verdict]] = {
    "lint": Lint.run,
    "typecheck": lambda changed, _merge_base: Front.typecheck(changed),
    "build": lambda changed, _merge_base: Front.build(changed),
    "test": lambda changed, merge_base: Tests.run(changed, added_paths(merge_base), merge_base),
}


def run_block(block: str, base: str) -> Verdict:
    try:
        merge_base = _git("merge-base", "HEAD", base).strip()
        changed = changed_paths(merge_base)
    except subprocess.CalledProcessError as error:
        return Verdict(
            "UNMEASURED", f"cannot scope the change against {base}: {error.stderr.strip()}"
        )
    print(f"# pre-pr-gate {block}: {len(changed)} changed path(s) since {merge_base[:12]} ({base})")
    for path in changed:
        print(f"#   {path}")
    return BLOCKS[block](changed, merge_base)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("block", choices=BLOCKS)
    parser.add_argument(
        "--base", default=CFG.BASE, help=f"ref the change is scoped against (default {CFG.BASE})"
    )
    arguments = parser.parse_args(argv)
    verdict = run_block(arguments.block, arguments.base)
    print(f"pre-pr-gate {arguments.block}: {verdict.status}: {verdict.reason}")
    return EXIT_OF[verdict.status]


if __name__ == "__main__":
    sys.exit(main())
