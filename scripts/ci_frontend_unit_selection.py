"""Pick the frontend unit tests (`tests/unit/*.test.mjs`) a pull request's change can reach.

ci.yml's `frontend` job runs the picked files on a pull request and the whole suite on a push to
main, the nightly schedule and a dispatch (issue #10882). The lane gate and a person can call it:

    python3 -m scripts.ci_frontend_unit_selection --changed <repo path>... --list-out <file>

It prints one `selected N of M` line with the reason and writes one path per line, relative to
apps/webui/frontend. `mode=all` writes every path. Any other outcome is a non-zero exit, and the
caller then runs the whole suite: a selector that cannot answer never means "run nothing".

Graph edges, from a file to what it reads:
  - import / export-from / dynamic import specifiers (relative, `$lib/`, `/src/`) and
    `import.meta.glob` patterns. `import type` and `export type` edges are left out: they are
    erased before a test runs, and `pnpm check` in the same job covers types;
  - in test code (tests/unit, scripts): a quoted or template file name is matched by path suffix,
    so `source('lib/x.svelte')`, `${SRC}/lib/x.svelte` and `join(dir, 'x.svelte')` all resolve;
    a `${name}.svelte` template matches the bare names in that file; a directory literal reads
    the directory's files (at most MAX_DIRECTORY_FILES, or all of them when the test walks
    directories).
A test with no edge to what it reads always runs, worked out on every run and not from a list
(`unresolved_readers`): it walks directories or reads files and no literal in it names one.
ci/frontend-unit-always-run.txt and ci/frontend-unit-links.txt hold the measured exceptions.

A deleted file keeps its edges (the old path is matched as if it were there).

Falls back to ALL (fail-safe, never fewer) when a global input changed (manifest, lockfile,
tsconfig, svelte/vite config, the unit-test runner config), the change set is empty, or the
selection is over `ALL_SHARE` of the suite. An empty selection is an error.

The selection also takes the unit tests the PR body's `CI-Tests:` lines name, because the pytest
selector hands frontend declarations to this job; `main()` reads the body from the `PR_BODY` env
var (or `--declared`).

Requirements:
- ✔︎ ✅ 🎯 A changed source file selects every unit test that reaches it, directly or transitively.
    [if] a test loads src/lib/a.ts, which imports ./b.ts, and b.ts changes [then ⛔️ unless selected]
    [if] a test names a directory and a file under it changes [then ⛔️ unless selected]
    [if] a changed test file is not selected [then ⛔️]
    [if] a deleted or renamed module drops the tests that still import it [then ⛔️]
- ✔︎ ✅ 🎯 A test that reads source as text or walks directories is selected, or always runs.
    [if] a test reads a file it names only by suffix, and that file changes [then ⛔️ unless selected]
    [if] a test walks a tree it does not name [then ⛔️ unless it always runs]
- ✔︎ ✅ 🎯 Whole-tree guards always run; backend changes select the backend-booting tests.
    [if] a listed always-run test is missing from a narrowed selection [then ⛔️]
    [if] a .py change does not select a test that starts the real daemon [then ⛔️]
- ✔︎ ✅ 🎯 A computed-path loader is selected through its explicit link.
    [if] a change matching a LINKS_FILE glob does not select the linked test [then ⛔️]
- ✔︎ ✅ 🎯 Global inputs and oversize selections run everything; nothing selected is an error.
    [if] package.json or pnpm-lock.yaml changes and the mode is not `all` [then ⛔️]
    [if] more than ALL_SHARE of the suite is selected and the mode is not `all` [then ⛔️]
    [if] an empty selection exits 0 [then ⛔️]
    [if] an unrelated test is selected for a leaf change [then ⛔️]
- ✔︎ ✅ 🎯 A frontend unit test the PR body's `CI-Tests:` lines name is selected even when the graph misses it.
    [if] a declared unit test that no changed file reaches is not selected [then ⛔️]
    [if] a declared unit test that does not exist does not fail loud [then ⛔️]
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import sys
from collections import defaultdict, deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from scripts.ci_required_gate import merge_commit_changed_files
from scripts.ci_test_selection_declarations import declared_tests

FRONTEND = "apps/webui/frontend"
UNIT_DIR = "tests/unit"
#: Extensions an import may leave off.
SOURCE_SUFFIXES = (".ts", ".tsx", ".js", ".mjs", ".svelte", ".json", ".css")
#: Files read for edges.
CODE_SUFFIXES = (".ts", ".tsx", ".js", ".mjs", ".svelte")
#: Frontend trees that hold installed, generated or build output, never an input.
SKIP_DIRS = frozenset({"node_modules", ".svelte-kit", "build", "storybook-static", "test-results", "coverage"})
#: Inputs every unit test depends on through the toolchain; a change here runs the suite.
GLOBAL_INPUTS = re.compile(
    r"^(package\.json|pnpm-lock\.yaml|pnpm-workspace\.yaml|\.nvmrc|\.npmrc|tsconfig[^/]*\.json|svelte\.config\.js"
    r"|vite[^/]*\.ts|patches/.*|tests/unit/esbuild-tsconfig\.mjs|tests/unit/load-typescript\.mjs"
    r"|tests/unit/import-bundled-source\.mjs|tests/unit/support/.*"
    r"|scripts/(unit-test-seam-check|ensure-unit-browsers|worktree-node-modules)\.mjs)$"
)
#: A test that does not walk directories but names one reads it all, up to this many files.
MAX_DIRECTORY_FILES = 60
#: Whole-tree guard tests every narrowed run keeps (repo-relative list, one frontend test per line).
ALWAYS_RUN_FILE = "ci/frontend-unit-always-run.txt"
#: Explicit edges for tests that load code through a computed path (`<glob> -> <test>`).
LINKS_FILE = "ci/frontend-unit-links.txt"
#: A unit test that boots the Python backend (the real daemon, a fixture server, a uv-run script)
#: depends on backend code no import edge reaches; any backend change selects all of them.
BACKEND_TEST = re.compile(r"fixtures/real-daemon\.mjs|fixture-process\.mjs|resolveUv\(|\.py['\"]")
BACKEND_CHANGE = re.compile(r"\.py$|^apps/webui/openapi\.json$|^uv\.lock$|^pyproject\.toml$|^pylock[^/]*\.toml$")
#: Over this share of the suite, the whole suite is cheaper to reason about than the list.
ALL_SHARE = 0.75

_IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(\s*|\bimport\s+|\brequire\s*\(\s*)['"]([^'"\n]+)['"]""")
#: Statements erased before a test runs. Cut out of the text first, so an import this does not
#: recognise stays an edge instead of vanishing.
_TYPE_ONLY = re.compile(
    r"""\b(?:import|export)\s+type\s+(?!from\b)(?:\{[^}]*\}|\*(?:\s+as\s+[\w$]+)?|[\w$]+)\s*from\s*['"][^'"\n]+['"]"""
)
_GLOB_CALL = re.compile(r"import\.meta\.glob\s*(?:<[^>]*>)?\(\s*(\[[^\]]*\]|['\"][^'\"]+['\"])")
_QUOTED = re.compile(r"""['"]([^'"]+)['"]""")
_SEGMENTS = r"[\w@$.+()\[\]~-]+(?:/[\w@$.+()\[\]~-]+)*"
#: A file name with an extension, right after a quote or a `${...}` and right before a quote.
_FILE_LITERAL = re.compile(rf"""(?<=['"`}}])/?({_SEGMENTS}\.[A-Za-z][A-Za-z0-9]{{0,11}})(?=['"`?#])""")
#: A path with at least one slash (a directory, or a file with its extension left off).
_PATH_LITERAL = re.compile(rf"""(?<=['"`}}])((?:\.{{1,2}}/|/)?{_SEGMENTS}/?)(?=['"`$])""")
#: `${name}.svelte`: the file name is a variable.
_NAMED_TEMPLATE = re.compile(r"\}\.(?:svelte|ts|tsx|js|mjs|json|css)\b")
_BARE_NAME = re.compile(r"""['"]([A-Za-z][\w.-]{2,})['"]""")
_READS_FILES = re.compile(
    r"\b(?:readFile|readFileSync|readdir|readdirSync|globSync|opendir|createReadStream)\b|ls-files"
)
_WALKS = re.compile(r"\b(?:readdir|readdirSync|globSync|opendir|opendirSync)\b|ls-files")
#: A walking helper the graph already models (it expands `import.meta.glob`, read as edges above).
MODELLED_WALKERS = frozenset({"vite-eager-glob-plugin.mjs"})
#: `/*` only after a boundary: `'./*.ts'` is a glob, not a comment.
_COMMENT = re.compile(r"(?:^|(?<=[\s;{}(),]))/\*.*?\*/|^[ \t]*//[^\n]*", re.S | re.M)


@dataclass(frozen=True)
class Selection:
    mode: str  # all | selected
    reason: str
    tests: tuple[str, ...]
    total: int = 0


# ----- files -----------------------------------------------------------------------------


@dataclass
class Tree:
    """The frontend files on disk plus `extra` changed files, found by path or by path suffix."""

    root: Path
    files: set[Path]
    by_name: dict[str, list[Path]] = field(default_factory=lambda: defaultdict(list))
    by_stem: dict[str, list[Path]] = field(default_factory=lambda: defaultdict(list))
    by_dir: dict[Path, list[Path]] = field(default_factory=lambda: defaultdict(list))
    #: `files` as strings: `module` probes up to nine spellings per import, and building a Path
    #: for each probe was most of the selector's CPU time on the real tree (Mon 7 Dec).
    texts: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.texts = {os.fspath(path) for path in self.files}
        for path in self.files:
            self.by_name[path.name].append(path)
            self.by_stem[path.name.split(".", 1)[0]].append(path)
            for parent in path.parents:
                self.by_dir[parent].append(path)
                if parent == self.root.parents[2]:
                    break

    @classmethod
    def read(cls, root: Path, extra: Iterable[Path] = ()) -> Tree:
        files: set[Path] = set()
        for base, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            files.update(Path(base, name) for name in names)
        return cls(root, files | set(extra))

    def is_test_code(self, path: Path) -> bool:
        return path.is_relative_to(self.root / UNIT_DIR) or path.is_relative_to(self.root / "scripts")

    def module(self, base: Path, spec: str) -> list[Path]:
        """The file `spec` names from directory `base`, with its extension or index file filled in."""
        spec = spec.split("?", 1)[0].split("#", 1)[0]
        if spec.startswith("$lib/"):
            candidates = [self.root / "src/lib" / spec[5:]]
        elif spec.startswith("/"):
            candidates = [self.root / spec.lstrip("/")]
        else:
            candidates = [base / spec, self.root / spec]
        for candidate in candidates:
            text = os.path.normpath(candidate)
            variants = [text, *(f"{text}{s}" for s in SOURCE_SUFFIXES), f"{text}/index.ts", f"{text}/index.js"]
            if text.endswith(".js"):
                variants.append(f"{text[:-3]}.ts")
            for variant in variants:
                if variant in self.texts:
                    return [Path(variant)]
        return []

    def suffix(self, literal: str) -> list[Path]:
        """Every file whose path ends with `literal`, at a directory boundary."""
        tail = "/" + re.sub(r"^(?:\.{0,2}/)+", "", literal)
        return [p for p in self.by_name.get(tail.rsplit("/", 1)[1], ()) if p.as_posix().endswith(tail)]

    def directory(self, base: Path, literal: str) -> list[Path]:
        """The files under the directory `literal` names from the test, the frontend or the repository."""
        for anchor in (base, self.root, self.root / "src", self.root.parents[2]):
            path = Path(os.path.normpath(anchor / literal.lstrip("/")))
            if path in self.by_dir and path != self.root.parents[2]:
                return self.by_dir[path]
        return []


def _pattern_files(tree: Tree, base: Path, call: str) -> set[Path]:
    """Files an `import.meta.glob` call names; `!` patterns only widen nothing, so they are ignored."""
    found: set[Path] = set()
    for pattern in _QUOTED.findall(call):
        if pattern.startswith("!"):
            continue
        anchor = tree.root / pattern.lstrip("/") if pattern.startswith("/") else base / pattern
        if pattern.startswith("$lib/"):
            anchor = tree.root / "src/lib" / pattern[5:]
        text = os.path.normpath(anchor).replace("/**/", "/*")
        prefix = Path(re.split(r"[*?{\[]", text, maxsplit=1)[0]).parent if "*" in text else Path(text).parent
        found.update(p for p in tree.by_dir.get(prefix, ()) if fnmatch.fnmatchcase(p.as_posix(), text))
    return found


# ----- graph -----------------------------------------------------------------------------


def _literal_reads(tree: Tree, path: Path, code: str, *, walks: bool, directories: bool) -> set[Path]:
    """Files the string literals of one test-code file name."""
    found: set[Path] = set()
    for literal in set(_FILE_LITERAL.findall(code)):
        found.update(tree.module(path.parent, literal) or tree.suffix(literal))
    for literal in set(_PATH_LITERAL.findall(code)):
        if "/" in literal:
            found.update(tree.module(path.parent, literal))
        if directories and ("/" in literal or walks):
            under = tree.directory(path.parent, literal)
            if walks or len(under) <= MAX_DIRECTORY_FILES:
                found.update(under)
    if _NAMED_TEMPLATE.search(code):
        for name in set(_BARE_NAME.findall(code)):
            found.update(tree.by_stem.get(name, ()))
    return found


@dataclass
class Graph:
    tree: Tree
    reads: dict[Path, set[Path]]
    #: Test-code files that read files or walk directories, and whose literals name none of them.
    unresolved: set[Path]

    def readers(self) -> dict[Path, set[Path]]:
        inverse: dict[Path, set[Path]] = defaultdict(set)
        for path, targets in self.reads.items():
            for target in targets:
                inverse[target].add(path)
        return inverse


def read_graph(tree: Tree, *, runtime_only: bool) -> Graph:
    reads: dict[Path, set[Path]] = {}
    literal: dict[Path, set[Path]] = {}
    text: dict[Path, str] = {}
    for path in tree.files:
        if path.suffix not in CODE_SUFFIXES or not path.is_relative_to(tree.root) or not path.is_file():
            continue
        code = _COMMENT.sub("", path.read_text(encoding="utf-8", errors="replace"))
        text[path] = code
        specs = _IMPORT.findall(_TYPE_ONLY.sub("", code) if runtime_only else code)
        targets = {t for s in specs if s.startswith((".", "$lib/", "/src/")) for t in tree.module(path.parent, s)}
        for call in _GLOB_CALL.findall(code):
            targets |= _pattern_files(tree, path.parent, call)
        reads[path] = targets
    test_code = [p for p in text if tree.is_test_code(p)]
    # A helper that walks makes its importers walkers: the directory is an argument they pass.
    walkers = {p for p in test_code if _WALKS.search(text[p]) and p.name not in MODELLED_WALKERS}
    queue = deque(walkers)
    importers: dict[Path, set[Path]] = defaultdict(set)
    for path in test_code:
        for target in reads[path]:
            importers[target].add(path)
    while queue:
        for path in importers[queue.popleft()] - walkers:
            walkers.add(path)
            queue.append(path)
    for path in test_code:
        # A shared helper's directory literals are generic roots, so only tests and scripts read them.
        helper = path.is_relative_to(tree.root / UNIT_DIR) and not path.name.endswith(".test.mjs")
        literal[path] = _literal_reads(tree, path, text[path], walks=path in walkers, directories=not helper) - {path}
    unresolved = {
        p
        for p in test_code
        if (_READS_FILES.search(text[p]) or p in walkers)
        and not any(not tree.is_test_code(t) for source in (p, *(reads[p] & literal.keys())) for t in literal[source])
    }
    for path in test_code:
        reads[path] |= literal[path]
    return Graph(tree, reads, unresolved)


def reverse_graph(root: Path) -> dict[Path, set[Path]]:
    """file -> the files that read it, type-only edges included."""
    return read_graph(Tree.read(root), runtime_only=False).readers()


# ----- selection -------------------------------------------------------------------------


def _is_unit_test(root: Path, path: Path) -> bool:
    return path.parent == root / UNIT_DIR and path.name.endswith(".test.mjs")


def _walk(readers: dict[Path, set[Path]], start: list[Path]) -> set[Path]:
    """Every file reading `start`, transitively."""
    seen: set[Path] = set()
    queue = deque(start)
    while queue:
        node = queue.popleft()
        if node not in seen:
            seen.add(node)
            queue.extend(readers.get(node, ()))
    return seen


def unresolved_readers(root: Path, graph: Graph) -> set[Path]:
    """Unit tests that read files no edge names, so any change may reach them."""
    return {p for p in graph.unresolved if _is_unit_test(root, p)}


def always_run_tests(root: Path) -> set[Path]:
    """The guard tests `ALWAYS_RUN_FILE` names; a missing file or a listed test that does not exist fails."""
    listing = root.parents[2] / ALWAYS_RUN_FILE
    names = [line.split("#", 1)[0].strip() for line in listing.read_text(encoding="utf-8").splitlines()]
    tests = {(root / name).resolve() for name in names if name}
    missing = sorted(str(t) for t in tests if not t.is_file())
    if missing:
        raise FileNotFoundError(f"{ALWAYS_RUN_FILE} names tests that do not exist: {missing}")
    return tests


def linked_tests(root: Path, relative: list[str]) -> set[Path]:
    """Tests `LINKS_FILE` ties to a changed frontend path; a listed test that does not exist fails."""
    tests: set[Path] = set()
    for raw in (root.parents[2] / LINKS_FILE).read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        pattern, _, test = (part.strip() for part in line.partition("->"))
        path = (root / test).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"{LINKS_FILE} links {pattern} to a test that does not exist: {test}")
        if any(fnmatch.fnmatchcase(changed, pattern) for changed in relative):
            tests.add(path)
    return tests


def declared_unit_tests(root: Path, declared: Sequence[str]) -> set[Path]:
    """Unit tests a PR body's `CI-Tests:` lines name; a named unit test that does not exist fails.

    Other declarations (pytest modules, e2e specs) belong to other lanes and are ignored here.
    """
    prefix = f"{FRONTEND}/{UNIT_DIR}/"
    named = [d for d in declared if d.startswith(prefix) and d.endswith(".test.mjs") and "/" not in d[len(prefix) :]]
    tests = {(root.parents[2] / d).resolve() for d in named}
    missing = sorted(d for d in named if not (root.parents[2] / d).is_file())
    if missing:
        raise FileNotFoundError(f"CI-Tests declares unit tests that do not exist: {missing}")
    return tests


def backend_tests(root: Path) -> set[Path]:
    return {
        p.resolve()
        for p in (root / UNIT_DIR).glob("*.test.mjs")
        if BACKEND_TEST.search(p.read_text(encoding="utf-8", errors="replace"))
    }


def select(root: Path, changed: list[str], declared: Sequence[str] = ()) -> Selection:
    root = root.resolve()
    repo = root.parents[2]
    prefix = f"{FRONTEND}/"
    relative = [c[len(prefix) :] for c in changed if c.startswith(prefix)]
    suite = sorted((root / UNIT_DIR).glob("*.test.mjs"))
    everything = tuple(p.relative_to(root).as_posix() for p in suite)
    global_hits = [c for c in relative if GLOBAL_INPUTS.match(c)]
    if global_hits:
        return Selection("all", f"global input changed: {', '.join(global_hits[:5])}", everything, len(suite))
    if not changed:
        return Selection("all", "the change set is empty, so it was not measured", everything, len(suite))
    seeds = [repo / c for c in changed]
    graph = read_graph(Tree.read(root, seeds), runtime_only=True)
    reached = _walk(graph.readers(), seeds)
    if any(BACKEND_CHANGE.search(c) for c in changed):
        reached |= backend_tests(root)
    kept = always_run_tests(root) | linked_tests(root, relative) | unresolved_readers(root, graph)
    from_declarations = declared_unit_tests(root, declared)
    tests = [p for p in suite if p in reached | kept | from_declarations]
    if not tests:
        raise RuntimeError(f"empty selection for {len(changed)} changed file(s): refusing to run no unit test")
    if len(tests) > ALL_SHARE * len(suite):
        reason = f"{len(tests)} of {len(suite)} unit test files reached (over {ALL_SHARE:.0%})"
        return Selection("all", reason, everything, len(suite))
    names = tuple(p.relative_to(root).as_posix() for p in tests)
    by_change = sum(1 for p in tests if p in reached)
    reason = f"{by_change} reach the change, {len(tests) - by_change} always run or are declared"
    return Selection("selected", reason, names, len(suite))


# ----- CLI -------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--changed-from-merge-commit", action="store_true", help="diff HEAD^1..HEAD (pull_request)")
    parser.add_argument("--changed", nargs="*", default=None, help="changed repo paths (instead of git)")
    parser.add_argument(
        "--declared", nargs="*", default=None, help="CI-Tests paths (instead of parsing the PR_BODY env var)"
    )
    parser.add_argument("--list-out", type=Path, required=True, help="file to write the selected test paths into")
    args = parser.parse_args(argv)
    if args.changed_from_merge_commit:
        changed = merge_commit_changed_files(args.repo)
    elif args.changed is not None:
        changed = args.changed
    else:
        parser.error("give --changed-from-merge-commit or --changed")
    declared = args.declared if args.declared is not None else declared_tests(os.environ.get("PR_BODY", ""))
    result = select(args.repo / FRONTEND, changed, declared)
    args.list_out.write_text("".join(f"{t}\n" for t in result.tests), encoding="utf-8")
    print(
        f"[frontend-unit-selection] selected {len(result.tests)} of {result.total} unit test files "
        f"(mode={result.mode}, {len(changed)} changed file(s), {len(declared)} declared): {result.reason}"
    )
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"mode={result.mode}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
