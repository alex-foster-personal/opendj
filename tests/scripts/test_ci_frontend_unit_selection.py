"""scripts/ci_frontend_unit_selection.py: the frontend unit tests a pull request reaches.

Regression lines:
  - [if] a transitive importer's test is not selected for a leaf change [then] fail, [else stop].
  - [if] a test naming a small src/ directory is not selected for a change under it [then] fail, [else stop].
  - [if] a changed test file is not selected [then] fail, [else stop].
  - [if] a manifest change does not run everything [then] fail, [else stop].
  - [if] an unrelated test is selected [then] fail, [else stop].
  - [if] a deleted module drops the tests that still import it [then] fail, [else stop].
  - [if] a test that reads a file as text, by any path spelling, is not selected for it [then] fail, [else stop].
  - [if] a test that walks a tree it does not name is left out of a narrowed run [then] fail, [else stop].
  - [if] an empty selection or an empty change set runs no test [then] fail, [else stop].

-Claude
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

import scripts.ci_frontend_unit_selection as selection
from scripts.ci_frontend_unit_selection import FRONTEND, select

pytestmark = pytest.mark.requirement("CIBUDGET-16921")

REPO = Path(__file__).resolve().parents[2]


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / FRONTEND
    files = {
        "src/lib/a.ts": "import { b } from './b';\nexport const a = b;\n",
        "src/lib/b.ts": "export const b = 1;\n",
        "src/lib/other.ts": "export const o = 1;\n",
        "src/routes/admin/x.ts": "export const x = 1;\n",
        "tests/unit/a.test.mjs": "await loadTypeScriptModule('src/lib/a.ts');\n",
        "tests/unit/admin.test.mjs": "const d = '../../src/routes/admin';\n",
        "tests/unit/other.test.mjs": "await loadTypeScriptModule('$lib/other.ts');\n",
        "tests/unit/filler1.test.mjs": "\n",
        "tests/unit/filler2.test.mjs": "\n",
        "tests/unit/filler3.test.mjs": "\n",
        "package.json": "{}\n",
        "tests/unit/guard.test.mjs": "scan everything\n",
        "tests/unit/daemon.test.mjs": "import { startRealDaemon } from './fixtures/real-daemon.mjs';\n",
    }
    (tmp_path / "ci").mkdir(exist_ok=True)
    (tmp_path / "ci/frontend-unit-always-run.txt").write_text("# guards\ntests/unit/guard.test.mjs\n")
    (tmp_path / "ci/frontend-unit-links.txt").write_text(
        "# links\nsrc/routes/admin/*.txt -> tests/unit/filler1.test.mjs\n"
    )
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def test_a_leaf_change_selects_its_transitive_tests_only(tmp_path: Path) -> None:
    result = select(_tree(tmp_path), [f"{FRONTEND}/src/lib/b.ts"])
    assert (result.mode, result.tests) == ("selected", ("tests/unit/a.test.mjs", "tests/unit/guard.test.mjs"))


def test_a_directory_literal_selects_its_test(tmp_path: Path) -> None:
    result = select(_tree(tmp_path), [f"{FRONTEND}/src/routes/admin/x.ts"])
    assert result.tests == ("tests/unit/admin.test.mjs", "tests/unit/guard.test.mjs")


def test_a_changed_test_selects_itself(tmp_path: Path) -> None:
    assert select(_tree(tmp_path), [f"{FRONTEND}/tests/unit/other.test.mjs"]).tests == (
        "tests/unit/guard.test.mjs",
        "tests/unit/other.test.mjs",
    )


def test_a_manifest_change_runs_everything(tmp_path: Path) -> None:
    assert select(_tree(tmp_path), [f"{FRONTEND}/package.json"]).mode == "all"


def test_a_backend_change_selects_the_daemon_tests_and_the_guards(tmp_path: Path) -> None:
    """[if] a .py change skips a test that starts the real daemon [then] fail, [else stop]."""
    assert select(_tree(tmp_path), ["apps/x.py"]).tests == ("tests/unit/daemon.test.mjs", "tests/unit/guard.test.mjs")


def test_an_unreached_non_backend_change_runs_only_the_guards(tmp_path: Path) -> None:
    """[if] a guard is missing from a narrowed run [then] fail, [else stop]."""
    assert select(_tree(tmp_path), ["docs/a.md"]).tests == ("tests/unit/guard.test.mjs",)


def _with(root: Path, **files: str) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def _reaches(root: Path, changed: str, test: str) -> bool:
    return f"tests/unit/{test}" in select(root, [changed]).tests


def test_a_deleted_module_selects_the_tests_that_still_import_it(tmp_path: Path) -> None:
    """[if] deleting b.ts drops the test that reaches it [then] fail, [else stop]."""
    root = _tree(tmp_path)
    (root / "src/lib/b.ts").unlink()
    assert _reaches(root, f"{FRONTEND}/src/lib/b.ts", "a.test.mjs")


@pytest.mark.parametrize(
    "read",
    [
        "readFileSync('src/lib/ui/Knob.svelte')",
        "readFileSync(new URL('../../src/lib/ui/Knob.svelte', import.meta.url))",
        "readFileSync(`${SRC}/lib/ui/Knob.svelte`)",
        "readFileSync(`${SRC}lib/ui/Knob.svelte`)",
        "readFileSync(join(SRC, 'lib', 'ui', 'Knob.svelte'))",
        "source('lib/ui/Knob.svelte')",
        "await vite.ssrLoadModule('/src/lib/ui/Knob.svelte')",
        "for (const n of ['Dial', 'Knob']) readFileSync(`${DIR}/${n}.svelte`)",
        "const dir = '../../src/lib/ui'; for (const f of readdirSync(dir)) read(f)",
        "const dir = join(SRC, 'lib/ui'); for (const f of readdirSync(dir)) read(f)",
    ],
)
def test_a_test_that_reads_source_as_text_is_selected(tmp_path: Path, read: str) -> None:
    """[if] a path spelling the tests use is not an edge [then] the miss is silent, so fail, [else stop]."""
    root = _with(_tree(tmp_path), **{"src/lib/ui/Knob.svelte": "<b/>\n", "tests/unit/text.test.mjs": f"{read};\n"})
    assert _reaches(root, f"{FRONTEND}/src/lib/ui/Knob.svelte", "text.test.mjs")
    assert not _reaches(root, f"{FRONTEND}/src/lib/other.ts", "text.test.mjs")


def test_a_test_reading_a_file_outside_the_frontend_is_selected(tmp_path: Path) -> None:
    """[if] a change outside the frontend tree skips the test that reads it [then] fail, [else stop]."""
    reads = "readFileSync(new URL('../../../../desktop/electron/main.ts', import.meta.url));\n"
    root = _with(_tree(tmp_path), **{"tests/unit/shell.test.mjs": reads})
    assert _reaches(root, "apps/desktop/electron/main.ts", "shell.test.mjs")


@pytest.mark.parametrize(
    "walk",
    [
        "for (const f of readdirSync(process.env.TREE)) read(f);\n",
        "const files = execFileSync('git', ['ls-files']);\n",
        "const text = readFileSync(process.env.ANY);\n",
        "import { walk } from './walk.mjs';\nwalk(process.env.TREE);\n",
    ],
)
def test_a_reader_that_names_no_file_always_runs(tmp_path: Path, walk: str) -> None:
    """[if] a new test reads a tree no literal names and is left out [then] the miss is silent, so fail, [else stop]."""
    helper = "import { readdirSync } from 'node:fs';\nexport const walk = (d) => readdirSync(d);\n"
    root = _with(_tree(tmp_path), **{"tests/unit/walker.test.mjs": walk, "tests/unit/walk.mjs": helper})
    assert _reaches(root, f"{FRONTEND}/src/lib/other.ts", "walker.test.mjs")


def test_a_walker_reads_its_whole_directory_whatever_its_size(tmp_path: Path) -> None:
    """[if] a directory over MAX_DIRECTORY_FILES drops a walking test [then] fail, [else stop]."""
    many = {f"src/lib/big/m{i}.ts": "\n" for i in range(selection.MAX_DIRECTORY_FILES + 5)}
    walker = "for (const f of readdirSync(join(SRC, 'lib/big'))) read(f);\n"
    root = _with(_tree(tmp_path), **many, **{"tests/unit/big.test.mjs": walker})
    assert _reaches(root, f"{FRONTEND}/src/lib/big/m3.ts", "big.test.mjs")


def test_a_type_only_import_is_not_an_edge_but_a_value_import_beside_it_is(tmp_path: Path) -> None:
    """[if] an erased import selects tests, or a real one stops selecting them [then] fail, [else stop]."""
    root = _with(
        _tree(tmp_path),
        **{
            "src/lib/types.ts": "export type T = 1;\nexport const V = 1;\n",
            "src/lib/typed.ts": "import type { T } from './types';\n",
            "src/lib/valued.ts": "import { type T, V } from './types';\nexport type { T } from './types';\n",
            "tests/unit/typed.test.mjs": "load('src/lib/typed.ts');\n",
            "tests/unit/valued.test.mjs": "load('src/lib/valued.ts');\n",
        },
    )
    assert not _reaches(root, f"{FRONTEND}/src/lib/types.ts", "typed.test.mjs")
    assert _reaches(root, f"{FRONTEND}/src/lib/types.ts", "valued.test.mjs")
    assert root / "src/lib/typed.ts" in selection.reverse_graph(root)[root / "src/lib/types.ts"]


@pytest.mark.parametrize(
    "statement",
    [
        "import {\n\ta, // it's the first\n\tb, /* second */\n} from './b';\n",
        "import type from './b';\n",
        "import d, { type T, b } from './b';\n",
        "export * as ns from './b';\n",
        "import './b';\n",
        "const m = await import(\n\t'./b'\n);\n",
    ],
)
def test_every_runtime_import_form_is_an_edge(tmp_path: Path, statement: str) -> None:
    """[if] a comment or an unusual clause hides an import [then] the miss is silent, so fail, [else stop]."""
    root = _with(_tree(tmp_path), **{"src/lib/a.ts": statement})
    assert _reaches(root, f"{FRONTEND}/src/lib/b.ts", "a.test.mjs")


def test_a_glob_import_reaches_a_new_sibling(tmp_path: Path) -> None:
    """[if] a file `import.meta.glob` discovers selects nothing [then] fail, [else stop]."""
    root = _with(
        _tree(tmp_path),
        **{
            "src/lib/maps/entries.ts": "const m = import.meta.glob<M>(['./*.ts', '!./entries.ts'], { eager: true });\n",
            "src/lib/maps/new-map.ts": "export const map = 1;\n",
            "tests/unit/maps.test.mjs": "load('src/lib/maps/entries.ts');\n",
        },
    )
    assert _reaches(root, f"{FRONTEND}/src/lib/maps/new-map.ts", "maps.test.mjs")


def test_a_file_named_in_a_comment_is_not_an_edge(tmp_path: Path) -> None:
    root = _with(_tree(tmp_path), **{"tests/unit/note.test.mjs": "// see 'src/lib/other.ts'\nload('src/lib/a.ts');\n"})
    assert not _reaches(root, f"{FRONTEND}/src/lib/other.ts", "note.test.mjs")


# ----- this repository's tree -------------------------------------------------------


@pytest.mark.parametrize(
    ("changed", "test"),
    [
        # direct import, transitive import, text read, the computed path LINKS_FILE records
        ("src/lib/keyboard/selector-tree.ts", "selector-tree.test.mjs"),
        ("src/lib/context-menu/bind.ts", "usb-stick-menu.test.mjs"),
        ("src/lib/rb/waveform-design.ts", "waveform-design-render.test.mjs"),
        ("src/lib/components/library/TrackInspector.svelte", "artwork-cover.test.mjs"),
        ("tests/unit/fixtures/fake-web-audio.mjs", "iopin-12-stall-rebuild.test.mjs"),
    ],
)
def test_known_reaches_on_the_real_tree_inside_ten_seconds(changed: str, test: str) -> None:
    """[if] a known reach is lost, or the selector takes over 10 s [then] fail, [else stop]."""
    started = time.process_time()
    result = select(REPO / FRONTEND, [f"{FRONTEND}/{changed}"])
    assert time.process_time() - started < 10
    assert f"tests/unit/{test}" in result.tests
    assert result.mode == "selected" and result.total > 1000


def test_every_real_test_that_reads_files_has_an_edge_or_always_runs() -> None:
    """[if] a unit test reads files, names none of them and is left out of a narrowed run [then] fail, [else stop]."""
    root = REPO / FRONTEND
    graph = selection.read_graph(selection.Tree.read(root), runtime_only=True)
    readers = [p for p in graph.reads if p.parent == root / "tests/unit" and p.name.endswith(".test.mjs")]
    blind = {p for p in readers if selection._READS_FILES.search(p.read_text(encoding="utf-8")) and not graph.reads[p]}
    chosen = set(select(root, [f"{FRONTEND}/src/lib/keyboard/selector-tree.ts"]).tests)
    assert {p.relative_to(root).as_posix() for p in blind} <= chosen
    unresolved = selection.unresolved_readers(root, graph)
    assert unresolved, "control: the real tree has readers no literal resolves"
    assert {p.relative_to(root).as_posix() for p in unresolved} <= chosen


def test_a_missing_always_run_test_fails_loud(tmp_path: Path) -> None:
    """[if] a listed guard that does not exist is ignored silently [then] fail, [else stop]."""
    root = _tree(tmp_path)
    (tmp_path / "ci/frontend-unit-always-run.txt").write_text("tests/unit/gone.test.mjs\n")
    with pytest.raises(FileNotFoundError):
        select(root, ["docs/a.md"])


def test_a_linked_glob_selects_its_computed_path_test(tmp_path: Path) -> None:
    """[if] a change matching a link glob skips the linked test [then] fail, [else stop]."""
    result = select(_tree(tmp_path), [f"{FRONTEND}/src/routes/admin/notes.txt"])
    assert "tests/unit/filler1.test.mjs" in result.tests


def test_a_declared_unreached_test_is_selected(tmp_path: Path) -> None:
    """[if] a declared unit test that no changed file reaches is not selected [then] fail, [else stop]."""
    result = select(_tree(tmp_path), [f"{FRONTEND}/src/lib/b.ts"], [f"{FRONTEND}/tests/unit/filler2.test.mjs"])
    assert result.tests == ("tests/unit/a.test.mjs", "tests/unit/filler2.test.mjs", "tests/unit/guard.test.mjs")


def test_an_empty_selection_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a selection of nothing exits 0 [then] a pull request could run no test, so fail, [else stop]."""
    root = _tree(tmp_path)
    (tmp_path / "ci/frontend-unit-always-run.txt").write_text("")
    with pytest.raises(RuntimeError, match="empty selection"):
        select(root, ["docs/a.md"])
    monkeypatch.delenv("PR_BODY", raising=False)
    with pytest.raises(RuntimeError, match="empty selection"):
        selection.main(["--repo", str(tmp_path), "--changed", "docs/a.md", "--list-out", str(tmp_path / "l.txt")])
    declared = select(root, ["docs/a.md"], [f"{FRONTEND}/tests/unit/filler3.test.mjs"])
    assert (declared.mode, declared.tests) == ("selected", ("tests/unit/filler3.test.mjs",))


def test_an_empty_change_set_runs_everything(tmp_path: Path) -> None:
    """[if] an unmeasured change set narrows the run [then] fail, [else stop]."""
    result = select(_tree(tmp_path), [])
    assert result.mode == "all" and len(result.tests) == result.total == 8


def test_a_declared_missing_unit_test_fails_loud(tmp_path: Path) -> None:
    """[if] a declared unit test that does not exist does not fail loud [then] fail, [else stop]."""
    with pytest.raises(FileNotFoundError, match=r"nope\.test\.mjs"):
        select(_tree(tmp_path), ["docs/a.md"], [f"{FRONTEND}/tests/unit/nope.test.mjs"])


def test_non_unit_and_pytest_declarations_are_ignored(tmp_path: Path) -> None:
    """[if] a pytest or e2e declaration changes the unit selection [then] fail, [else stop]."""
    root = _tree(tmp_path)
    (root / "tests/e2e").mkdir(parents=True)
    (root / "tests/e2e/x.spec.ts").write_text("\n")
    declared = ["tests/scripts/test_x.py", f"{FRONTEND}/tests/e2e/x.spec.ts"]
    assert select(root, [f"{FRONTEND}/src/lib/b.ts"], declared) == select(root, [f"{FRONTEND}/src/lib/b.ts"])


def test_main_reads_declarations_from_pr_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] main ignores the PR_BODY CI-Tests lines [then] fail, [else stop]."""
    _tree(tmp_path)
    out = tmp_path / "list.txt"
    monkeypatch.setenv("PR_BODY", f"CI-Tests: {FRONTEND}/tests/unit/filler2.test.mjs -- graph cannot see it\n")
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    args = ["--repo", str(tmp_path), "--changed", f"{FRONTEND}/src/lib/b.ts", "--list-out", str(out)]
    assert selection.main(args) == 0
    assert "tests/unit/filler2.test.mjs" in out.read_text().splitlines()
