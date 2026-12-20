"""perf-lab stack manifest: one equality check decides whether two captures
compare. Identical manifests pass, every environment field refuses naming its
key, the code under test (commit, dirty diff, lockfiles) is the only allow-list,
and a missing manifest is UNKNOWN, never a pass."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Any

import pytest

from tests.perf.perflab_support import LAB, REPO, _chromium, _load, _node, _node_json

manifest = _load("manifest")


def _m(**over: Any) -> dict[str, Any]:
    base = {k: f"{k}-1" for k in manifest.KEYS}
    return {**base, "dirty": False, "host_cpus": 4, **over}


def test_the_code_under_test_is_exactly_commit_dirty_and_lockfiles() -> None:
    assert {"commit", "dirty", "pnpm_lock", "uv_lock", "exempt_content"} == manifest.CODE_UNDER_TEST
    assert set(manifest.DEPS) == {"pnpm_lock", "uv_lock", "exempt_content"}
    assert manifest.verdict(_m(), _m()) == (None, [])  # identical manifests compare
    assert manifest.verdict(_m(), _m(), frozenset()) == (None, [])


@pytest.mark.parametrize("key", manifest.KEYS)
def test_each_field_change_is_refused_by_name_outside_the_code_under_test(key: str) -> None:
    changed = _m(**{key: "other"})
    strict, _ = manifest.verdict(_m(), changed, frozenset())
    assert strict == f"stack manifests differ in {key}"  # with no allow-list, every key is checked
    why, deps = manifest.verdict(_m(), changed)
    if key == "exempt_content":
        # exempt bytes differ only when the lock differs: the same lock refuses, a different lock is a dependency difference
        assert (
            why
            == "stack manifests differ in exempt_content with the same pnpm lock (one lock builds the same packages)"
        )
        why, deps = manifest.verdict(_m(), _m(exempt_content="other", pnpm_lock="other-lock"))
        assert why is None and deps == ["pnpm_lock", "exempt_content"]
    elif key in manifest.CODE_UNDER_TEST:
        assert why is None and deps == ([key] if key in manifest.DEPS else [])
    else:
        assert why == f"stack manifests differ in {key}" and deps == []


@pytest.mark.parametrize(
    ("a", "b", "why"),
    [
        (None, _m(), "first capture: no stack manifest"),
        (_m(), None, "second capture: no stack manifest"),
        (_m(), {**_m(), "fixture": None}, "second capture: stack manifest lacks fixture"),
        (_m(), {k: v for k, v in _m().items() if k != "node_version"}, "second capture: stack manifest lacks node"),
        ({**_m(), "fixture": None}, {**_m(), "fixture": None}, "first capture: stack manifest lacks fixture"),
    ],
)
def test_a_missing_or_partial_manifest_is_unknown(a: Any, b: Any, why: str) -> None:
    got, deps = manifest.verdict(a, b)
    assert got is not None and got.startswith(why) and deps == [], got


def _git_exe() -> str:
    """git by absolute path, as the lab launches it."""
    git = shutil.which("git")
    assert git is not None and Path(git).is_absolute(), git
    return git


def _git(wt: Path, *args: str) -> None:
    subprocess.run([_git_exe(), "-C", str(wt), *args], check=True, capture_output=True)


def _repo(wt: Path) -> None:
    """A committed worktree holding the two lockfiles a manifest hashes."""
    (wt / "apps/webui/frontend").mkdir(parents=True)
    (wt / "apps/webui/frontend/pnpm-lock.yaml").write_text("lock: 1\n")
    (wt / "uv.lock").write_text("version = 1\n")
    _git(wt, "init", "-q")
    _git(wt, "add", "-A")
    _git(wt, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "init")


def test_build_measures_a_real_worktree_and_fixture(tmp_path: Path) -> None:
    """A real git worktree: clean reads dirty=False; an edit and an untracked
    file each change the dirty digest; the fixture digest follows names and
    bytes, not where the copy lives."""
    git, node = _git_exe(), _node()
    wt = tmp_path / "wt"
    _repo(wt)
    fix = tmp_path / "fixture"
    (fix / "sub").mkdir(parents=True)
    (fix / "sub/state.db").write_bytes(b"\0db")
    browser = {"executable": sys.executable, "version": "149.0"}

    def build(fixture: Path = fix) -> dict[str, Any]:
        return dict(manifest.build(wt, fixture, Path(sys.executable), node, git, browser, library_mode="local"))

    clean = build()
    assert manifest.problem(clean) is None and clean["dirty"] is False
    assert clean["uv_lock"] == manifest.sha256_file(wt / "uv.lock")
    assert clean["node_version"].startswith("v") and clean["python_version"] == sys.version
    # the bytes that run, never the install's path: the real interpreter and, for a
    # shared build like uv's, the libpython it loads; node by its real executable
    exe = os.path.realpath(sys.executable)
    files = [exe]
    if sysconfig.get_config_var("Py_ENABLE_SHARED"):
        lib = Path(sysconfig.get_config_var("LIBDIR")) / sysconfig.get_config_var("INSTSONAME")
        assert lib.is_file(), lib
        files.append(str(lib.resolve()))
    assert clean["python_sha256"] == manifest.interpreter_digest(files)
    assert clean["node_sha256"] == manifest.sha256_file(Path(node).resolve())
    assert clean["library_mode"] == "local"
    # the processor's model as the OS reports it, so same-arch boxes of another class never compare
    assert clean["host_cpu_model"] == manifest.cpu_model() and clean["host_cpu_model"].strip()
    # the OS release and build, so an OS update between two captures is UNKNOWN, never a regression
    assert clean["host_release"] == manifest.os_release() and platform.release() in clean["host_release"]
    if sys.platform.startswith("linux"):
        # derived from this host's own listing: verbatim on x86, built from the
        # MIDR fields on arm64 (whose cpuinfo prints no model name)
        derived = manifest.cpu_model_from_cpuinfo(Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace"))
        if derived is None:
            regs = sorted(Path("/sys/devices/system/cpu").glob("cpu[0-9]*/regs/identification/midr_el1"))
            derived = manifest.cpu_model_from_midr([r.read_text(encoding="ascii") for r in regs])
        assert clean["host_cpu_model"] == derived
    remote = dict(manifest.build(wt, fix, Path(sys.executable), node, git, browser, library_mode="remote"))
    assert manifest.verdict(clean, remote)[0] == "stack manifests differ in library_mode"
    copy = tmp_path / "copy"
    shutil.copytree(fix, copy)
    assert build(copy)["fixture"] == clean["fixture"]  # control: same names and bytes elsewhere
    (copy / "sub/state.db").write_bytes(b"\0dB")
    assert build(copy)["fixture"] != clean["fixture"]
    (copy / "sub/state.db").rename(copy / "state.db")
    (copy / "state.db").write_bytes(b"\0db")
    assert build(copy)["fixture"] != clean["fixture"]  # same bytes, other name
    (wt / "uv.lock").write_text("version = 2\n")
    edited = build()
    assert isinstance(edited["dirty"], str) and edited["uv_lock"] != clean["uv_lock"]
    (wt / "new.py").write_text("x = 1\n")
    untracked = build()
    assert isinstance(untracked["dirty"], str) and untracked["dirty"] != edited["dirty"]
    assert manifest.verdict(clean, untracked) == (None, ["uv_lock"])


def test_drift_rechecks_the_live_worktree_against_the_stack_manifest(tmp_path: Path) -> None:
    """Real manifest.py drift on a real worktree: unchanged exits 0; an edit, a
    lockfile change and a new commit after `up` each exit 1 naming the keys, and
    so does a browser executable replaced in place under the same version; a
    state file that cannot be read is UNKNOWN (2), never a pass."""
    git = _git_exe()
    wt = tmp_path / "wt"
    _repo(wt)
    fix = tmp_path / "fixture"
    fix.mkdir()
    # a real file standing at the executable path the stack recorded; it is only hashed, never run
    exe = tmp_path / "chrome"
    exe.write_bytes(b"build 1")
    browser = {"executable": str(exe), "version": "149.0"}
    m = manifest.build(wt, fix, Path(sys.executable), _node(), git, browser, library_mode="local")
    state = tmp_path / "stack.json"
    state.write_text(json.dumps({"worktree": str(wt), "git": git, "browser": str(exe), "manifest": m}))

    def drift() -> subprocess.CompletedProcess[str]:
        argv = [sys.executable, str(Path(manifest.__file__)), "drift", str(state)]
        return subprocess.run(argv, capture_output=True, text=True, check=False)

    r = drift()
    assert r.returncode == 0 and r.stdout == "", (r.stdout, r.stderr)  # control: nothing changed
    up = exe.stat()
    exe.write_bytes(b"build 2")  # reinstalled or patched: same path, same reported version
    r = drift()
    assert r.returncode == 1 and r.stdout.strip() == "changed since stack up: runtime:browser", r.stdout
    exe.write_bytes(b"build 1")
    r = drift()
    assert "runtime:browser" in r.stdout  # its original bytes back, but rewritten after `up`
    # the documented residual of the browser's stat re-check: same size, inode
    # and a restored mtime pass until the next `up`
    os.utime(exe, ns=(up.st_atime_ns, up.st_mtime_ns))
    assert drift().returncode == 0
    (wt / "a.py").write_text("x = 1\n")
    r = drift()
    assert r.returncode == 1 and r.stdout.strip() == "changed since stack up: dirty", r.stdout
    (wt / "uv.lock").write_text("version = 2\n")
    r = drift()
    assert r.returncode == 1 and "dirty, uv_lock" in r.stdout, r.stdout
    _git(wt, "add", "-A")
    _git(wt, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "edit")
    r = drift()
    assert r.returncode == 1 and r.stdout.strip().endswith("commit, uv_lock"), r.stdout  # clean again, new HEAD
    state.unlink()
    r = drift()
    assert r.returncode == 2 and "[UNKNOWN]" in r.stderr, r.stderr


def test_browser_identity_reads_the_version_from_a_real_launch() -> None:
    chrome = _chromium()
    got = manifest.browser_identity(_node(), chrome)
    assert got["executable"] == str(Path(chrome).resolve()) and got["version"].split(".")[0].isdigit(), got


def test_ledger_compare_gates_on_the_manifest(tmp_path: Path) -> None:
    """Real ledger.py: equal manifests compare, a lockfile change is reported
    as deps differ, a browser change and a missing manifest are UNKNOWN."""
    from tests.perf.test_perflab_ledger import _Ledger

    def compare(a: dict | None, b: dict | None) -> subprocess.CompletedProcess[str]:
        d = tmp_path / f"l{len(list(tmp_path.iterdir()))}"
        d.mkdir()
        led = _Ledger(d)
        assert led.add("r1", manifest=a).returncode == 0
        assert led.add("r2", manifest=b).returncode == 0
        return led.compare()

    assert compare(_m(), _m()).returncode == 0
    out = compare(_m(), _m(uv_lock="other", commit="other"))
    assert out.returncode == 0 and "deps differ: uv_lock" in out.stdout, out.stdout
    out = compare(_m(), _m(browser_sha256="other"))
    assert out.returncode == 3 and "[UNKNOWN] stack manifests differ in browser_sha256" in out.stdout, out.stdout
    out = compare(None, _m())
    assert out.returncode == 3 and "[UNKNOWN] first capture: no stack manifest" in out.stdout, out.stdout


def test_a_stack_serves_one_capture_and_refuses_a_second(tmp_path: Path) -> None:
    """Real driver.mjs on a real stack state: the first capture claims the
    stack (an exclusive create, so of concurrent drivers exactly one wins)
    before touching it, so a second capture, which would start on the
    first's warm engine and caches under the same cold-start manifest, is
    refused by name. Nothing serves this stack's url, so the first capture
    stops at the ownership check (stack.py show), after its claim and before
    anything is measured."""
    git = _git_exe()
    wt = tmp_path / "wt"
    _repo(wt)
    exe = tmp_path / "chrome"
    exe.write_bytes(b"not a browser")
    browser = {"executable": str(exe), "version": "149.0"}
    m = manifest.build(wt, tmp_path, Path(sys.executable), _node(), git, browser, library_mode="local")
    state = tmp_path / "stack.json"
    base = {"url": "http://127.0.0.1:9", "backend": 9, "worktree": str(wt), "git": git, "python": sys.executable}
    state.write_text(json.dumps({**base, "head": m["commit"], "browser": str(exe), "manifest": m}))

    def capture(out: Path) -> subprocess.CompletedProcess[str]:
        argv = [_node(), str(LAB / "driver.mjs"), "--stack", str(state), "--ids", "a", "--out", str(out)]
        return subprocess.run([*argv, "--scenario", "leak"], capture_output=True, text=True, timeout=120, check=False)

    first = capture(tmp_path / "run1")
    assert first.returncode != 0
    assert "stack stack is not the stack it recorded (stack.py show exit 3)" in first.stderr, first.stderr
    assert "is not answering" in first.stderr, first.stderr
    claim = tmp_path / "stack.json.claim"
    assert claim.read_text() == str((tmp_path / "run1").resolve()), first.stderr
    second = capture(tmp_path / "run2")
    assert second.returncode != 0
    assert f"was already captured into {(tmp_path / 'run1').resolve()}" in second.stderr, second.stderr
    assert not (tmp_path / "run2" / "driver.pid").exists()  # refused before it touched anything
    # two drivers started at once: the exclusive create admits exactly one
    claim.unlink()
    race = [_node(), str(LAB / "driver.mjs"), "--stack", str(state), "--ids", "a", "--scenario", "leak", "--out"]
    procs = [
        subprocess.Popen(
            [*race, str(tmp_path / f"race{i}")],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for i in range(4)
    ]
    errs = [p.communicate(timeout=120)[1] for p in procs]
    refused = [e for e in errs if "was already captured into" in e]
    assert len(refused) == 3, errs
    assert claim.read_text() in {str((tmp_path / f"race{i}").resolve()) for i in range(4)}


def test_a_capture_reproves_stack_ownership_when_it_ends() -> None:
    """The stack's processes are re-proven (stack.py show) after the measured
    phases too: an engine that died and whose port another server took during
    the capture would otherwise have its numbers kept under this manifest."""
    src = (LAB / "driver.mjs").read_text(encoding="utf-8")
    tail = src[src.index("const drift = stackState && stackDrift(stackState, opts.stack);") :]
    tail = tail[: tail.index("const media = await mediaDigests(")]
    assert "const owner = stackState && stackOwnership(stackState, opts.stack);" in tail
    assert "meta.errors.push(`capture: ${owner}`);" in tail and "meta.invalid ??= owner;" in tail


def test_a_venv_interpreter_is_identified_by_its_base_install(tmp_path: Path) -> None:
    """A real venv made with --copies, so its python is a file inside the venv
    rather than a link, as a Windows venv's Scripts launcher is: the files the
    manifest hashes are the base install's executable and, for a shared build,
    its libpython, exactly what the base interpreter itself reports (control),
    and nothing inside the venv. The Windows branch (the loaded DLL through
    sys.dllhandle) has no runner here."""
    base = Path(getattr(sys, "_base_executable", sys.executable)).resolve()
    venv = tmp_path / "venv"
    subprocess.run([str(base), "-m", "venv", "--copies", "--without-pip", str(venv)], check=True, timeout=120)
    vpy = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    assert vpy.is_file() and not vpy.is_symlink() and not vpy.resolve().is_relative_to(base.parent), vpy

    def files(python: Path) -> list[str]:
        out = subprocess.run([str(python), "-c", manifest._PY_FILES], capture_output=True, text=True, check=True)
        version, found = json.loads(out.stdout)
        assert version == sys.version
        return list(found)

    from_venv, from_base = files(vpy), files(base)
    assert from_venv == from_base, (from_venv, from_base)
    assert from_venv[0] == str(base)
    assert not any(Path(f).is_relative_to(venv.resolve()) for f in from_venv), from_venv
    if sysconfig.get_config_var("Py_ENABLE_SHARED"):
        assert len(from_venv) == 2 and Path(from_venv[1]).name.startswith("libpython"), from_venv


_MEASURING = """
import json, sys
sys.path.insert(0, sys.argv[1])
import manifest
d = manifest.measurement_deps(())
print(json.dumps({"python": d["python"], "python_sha256": d["python_sha256"], "files": manifest.running_interpreter_files()}))
"""


@pytest.mark.skipif(os.name == "nt", reason="builds a second interpreter tree with a lib symlink and POSIX exec bits")
def test_two_builds_of_one_python_version_are_two_measurement_identities(tmp_path: Path) -> None:
    """Codex's case for sampler.py and analyze.py: measurement_deps run by
    real interpreters. The base install, and the same base through a real
    --copies venv, record one identity (control), equal to what the stack
    manifest's _PY_FILES rules hash. A second build of the same version (the
    base executable with different bytes, beside the base's lib) reports the
    same version and a different python_sha256, the digest of its own bytes."""
    base = Path(getattr(sys, "_base_executable", sys.executable)).resolve()
    other = tmp_path / "other-build"
    (other / "bin").mkdir(parents=True)
    exe = other / "bin" / base.name
    exe.write_bytes(base.read_bytes() + b"\0another build")
    exe.chmod(0o755)
    (other / "lib").symlink_to(base.parent.parent / "lib")
    venv = tmp_path / "venv"
    subprocess.run([str(base), "-m", "venv", "--copies", "--without-pip", str(venv)], check=True, timeout=120)

    def ident(python: Path) -> dict[str, Any]:
        r = subprocess.run([str(python), "-c", _MEASURING, str(LAB)], capture_output=True, text=True, check=True)
        return dict(json.loads(r.stdout))

    a, via_venv, b = ident(base), ident(venv / "bin" / "python"), ident(exe)
    assert a == via_venv, (a, via_venv)
    py_files = json.loads(
        subprocess.run([str(base), "-c", manifest._PY_FILES], capture_output=True, text=True, check=True).stdout
    )[1]
    assert a["files"] == py_files and a["python_sha256"] == manifest.interpreter_digest(py_files)
    assert b["python"] == a["python"], (a, b)
    assert b["files"][0] == str(exe) and b["python_sha256"] == manifest.interpreter_digest(b["files"])
    assert b["python_sha256"] != a["python_sha256"]


def test_the_interpreter_digest_follows_its_bytes_not_its_path(tmp_path: Path) -> None:
    """Two installs at one prefix path with one version string can run
    different bytes: the digest is of the files, so a copy of the real
    interpreter elsewhere digests the same (control) and one changed byte
    does not; a bare program name is refused, never resolved against the
    working directory."""
    exe = Path(os.path.realpath(sys.executable))
    here = tmp_path / "a" / exe.name
    here.parent.mkdir()
    shutil.copyfile(exe, here)
    assert manifest.interpreter_digest([str(here)]) == manifest.interpreter_digest([str(exe)])
    patched = bytearray(exe.read_bytes())
    patched[-1] ^= 1
    there = tmp_path / "b" / exe.name
    there.parent.mkdir()
    there.write_bytes(bytes(patched))
    assert manifest.interpreter_digest([str(there)]) != manifest.interpreter_digest([str(exe)])
    with pytest.raises(ValueError, match="is not a resolved path"):
        manifest._resolved("node")


_REVISION = """
const { stackRevision } = await import(process.argv[1]);
const state = JSON.parse(process.argv[2]);
let got;
try { got = { revision: stackRevision(state, 'stack.json') }; } catch (e) { got = { error: e.message }; }
console.log(JSON.stringify(got));
"""


def test_a_dirty_stack_capture_is_filed_under_its_dirty_head_never_the_clean_sha(tmp_path: Path) -> None:
    """Codex's case: under `up --allow-dirty` the driver took the manifest's
    bare commit as the capture revision, so ledger add filed dirty numbers
    under the clean SHA. A real dirty tree's identity (stack.py
    tree_identity), the revision real node takes from that state, and real
    ledger add: the dirty head is filed verbatim, never under the clean SHA,
    and is never accepted as a --commit; a clean one is the bare SHA."""
    from tests.perf.perflab_support import _node_json
    from tests.perf.test_perflab_ledger import _Ledger

    stack = _load("stack")
    wt = tmp_path / "wt"
    _repo(wt)
    clean = stack.tree_identity(wt)
    (wt / "uv.lock").write_text("version = 2\n")
    dirty = stack.tree_identity(wt)
    sha = clean["revision"]
    assert dirty["revision"].startswith(f"{sha}+dirty."), dirty
    url = (LAB / "capture-meta.mjs").as_uri()

    def revision(tree: dict[str, Any]) -> str:
        # the state stack.py up writes: head from the tree, the manifest's commit is the bare SHA either way
        state = {"head": tree["revision"], "tree": tree, "manifest": {"commit": sha}}
        return str(_node_json(_REVISION, url, json.dumps(state))["revision"])

    assert revision(dirty) == dirty["revision"] != sha
    assert revision(clean) == sha  # control: a clean stack's capture is its commit
    assert _node_json(_REVISION, url, json.dumps({"manifest": {"commit": sha}})) == {
        "error": "stack.json names no head; bring the stack up with this stack.py"
    }
    led = _Ledger(tmp_path)
    for name, tree in (("dirty", dirty), ("clean", clean)):
        out = led.add(name, driver_extra={"opts": {**_ledger_opts(), "commit": revision(tree)}})
        assert out.returncode == 0, out.stderr
    # filed under what ran: the dirty head verbatim, never the clean SHA it started from
    filed = list(dict.fromkeys(e["sha"] for e in json.loads(led.path.read_text())["entries"]))
    assert filed == [dirty["revision"], sha], filed
    ledger = _load("ledger")
    assert ledger._capture_revision(dirty["revision"], None)[0] is None  # and never accepted as a --commit
    src = (LAB / "driver.mjs").read_text(encoding="utf-8")
    assert src.count("out.commit = stackRevision(state, out.stack);") == 1 and "state.manifest.commit" not in src


def _ledger_opts() -> dict[str, Any]:
    from tests.perf.test_perflab_ledger import OPTS

    return {**OPTS, "ids": ["a"]}


_GIT_CHILD = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import manifest
a = json.loads(sys.argv[2])
built = manifest.build(Path(a["wt"]), Path(a["fixture"]), Path(sys.executable), a["node"], a["git"], a["browser"], library_mode="local")
print(json.dumps({"commit": built["commit"], "dirty": built["dirty"], "drift": manifest.code_drift(a["state"])}))
"""


def test_git_reads_ignore_an_inherited_git_dir_work_tree_and_index(tmp_path: Path) -> None:
    """Codex's case: an operator shell (a git hook, a worktree script) can
    export GIT_DIR, GIT_WORK_TREE and GIT_INDEX_FILE, and `git -C wt` obeys
    them over -C. build() and code_drift() must still read wt itself, through
    envs.git_env. Each read runs in a real child process given an explicit
    environment that carries the redirection, as an operator's shell would
    pass it; this process's own environment is never changed. The control
    proves that environment really redirects a plain git read."""
    git = _git_exe()
    wt, other = tmp_path / "wt", tmp_path / "other"
    _repo(wt)
    _repo(other)
    (other / "uv.lock").write_text("version = 2\n")  # the other tree is dirty
    (other / "untracked.txt").write_text("x\n")
    _git(other, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qam", "second")
    (other / "uv.lock").write_text("version = 3\n")
    head = subprocess.run([git, "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    exe = tmp_path / "chrome"
    exe.write_bytes(b"build 1")
    browser = {"executable": str(exe), "version": "149.0"}
    fix = tmp_path / "fixture"
    fix.mkdir()
    m = manifest.build(wt, fix, Path(sys.executable), _node(), git, browser, library_mode="local")
    state = {"worktree": str(wt), "git": git, "browser": str(exe), "manifest": m}
    redirect = {
        **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        "GIT_DIR": str(other / ".git"),
        "GIT_WORK_TREE": str(other),
        "GIT_INDEX_FILE": str(other / ".git/index"),
    }
    redirected = subprocess.run(
        [git, "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True, check=True, env=redirect
    )
    assert redirected.stdout != head.stdout  # control: the redirection does move a plain git read
    args = {"wt": str(wt), "fixture": str(fix), "node": _node(), "git": git, "browser": browser, "state": state}

    def child() -> dict[str, Any]:
        argv = [sys.executable, "-c", _GIT_CHILD, str(LAB), json.dumps(args)]
        r = subprocess.run(argv, capture_output=True, text=True, check=False, env=redirect)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)

    assert child() == {"commit": head.stdout.strip(), "dirty": False, "drift": []}
    # the driver's own check runs manifest.py drift as a subprocess under the same environment
    sf = tmp_path / "stack.json"
    sf.write_text(json.dumps(state))
    argv = [sys.executable, str(Path(manifest.__file__)), "drift", str(sf)]
    r = subprocess.run(argv, capture_output=True, text=True, check=False, env=redirect)
    assert r.returncode == 0, (r.stdout, r.stderr)
    # and a real change in wt is still seen under that environment (the fix is not "never dirty")
    (wt / "uv.lock").write_text("version = 9\n")
    got = child()
    assert got["commit"] == head.stdout.strip() and got["dirty"] and got["drift"] == ["dirty", "uv_lock"], got


def test_every_git_subprocess_in_the_lab_goes_through_git_env() -> None:
    """The class, not the one site: every place a lab script launches git
    passes envs.git_env. A launch is found by its argv naming git ([git, ...]
    or [_exe("git"), ...]); the probe must find the two known launchers."""
    import re

    launches: list[tuple[str, str]] = []
    for f in sorted(LAB.glob("*.py")):
        src = f.read_text(encoding="utf-8")
        for m in re.finditer(
            r"subprocess\.(?:run|Popen|check_output|check_call)\(\s*\[\s*(?:git\b|_exe\(\"git\"\))", src
        ):
            start = src.rindex("\ndef ", 0, m.start())
            end = src.find("\ndef ", m.end())
            launches.append((f.name, src[start : end if end > 0 else len(src)]))
    assert {name for name, _ in launches} == {"manifest.py", "stack.py"}, launches  # the probe finds them
    for name, fn in launches:
        assert "git_env(os.environ)" in fn, (name, fn)
    for f in sorted(LAB.glob("*.mjs")):
        assert not re.search(r"""(?:spawn|exec)\w*\(\s*['"]git['"]""", f.read_text(encoding="utf-8")), f.name


def _dist(
    site: Path,
    name: str,
    version: str,
    files: dict[str, str],
    requires: tuple[str, ...] = (),
    compiled: tuple[str, ...] = (),
) -> None:
    """A real installed distribution in site: its files, a METADATA naming its
    requirements and a RECORD listing what it installed, as an installer writes
    (pip lists the bytecode it compiles too: compiled, not yet on disk)."""
    info = site / f"{name}-{version}.dist-info"
    info.mkdir(parents=True)
    meta = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n" + "".join(
        f"Requires-Dist: {r}\n" for r in requires
    )
    (info / "METADATA").write_text(meta)
    for rel, text in files.items():
        (site / rel).parent.mkdir(parents=True, exist_ok=True)
        (site / rel).write_text(text)
    # each installed file with the sha256 an installer records (RECORD itself
    # and bytecode compiled later carry none)
    hashed = [*files, f"{info.name}/METADATA"]
    rows = [f"{r},sha256={_record_hash(site / r)},{(site / r).stat().st_size}" for r in hashed]
    rows += [f"{r},," for r in (*compiled, f"{info.name}/RECORD")]
    (info / "RECORD").write_text("".join(f"{r}\n" for r in rows))


def _record_hash(p: Path) -> str:
    import base64
    import hashlib

    return base64.urlsafe_b64encode(hashlib.sha256(p.read_bytes()).digest()).rstrip(b"=").decode()


_DEPS_CHILD = """
import json, sys
sys.path.insert(0, sys.argv[1])
import manifest
d = manifest.measurement_deps(("measured",))
print(json.dumps({"version": d["measured"], "content": d["content_sha256"]}))
"""


def test_python_measurement_deps_identify_installed_bytes_not_versions(tmp_path: Path) -> None:
    """Codex's case for Python: a library patched or rebuilt under one version
    string must be another identity. Real installed distributions on disk, read
    by a real child interpreter through measurement_deps: changing a module's
    bytes, adding a module beside it, or changing a library it requires moves
    the identity at an unchanged version; an untouched install, and bytecode
    the interpreter writes on import, do not. An extra's requirement is not
    part of what loads."""
    site = tmp_path / "site"
    pyc = f"measured/__pycache__/__init__.{sys.implementation.cache_tag}.pyc"
    _dist(
        site, "measured", "1.0", {"measured/__init__.py": "X = 1\n"}, ("helper>=1", 'optional; extra == "dev"'), (pyc,)
    )
    _dist(site, "helper", "2.0", {"helper/__init__.py": "Y = 1\n"})
    _dist(site, "optional", "3.0", {"optional/__init__.py": "Z = 1\n"})
    env = {**{k: v for k, v in os.environ.items() if k != "PYTHONPATH"}, "PYTHONPATH": str(site)}

    def deps() -> dict[str, Any]:
        r = subprocess.run(
            [sys.executable, "-c", _DEPS_CHILD, str(LAB)], capture_output=True, text=True, check=False, env=env
        )
        assert r.returncode == 0, r.stderr
        return dict(json.loads(r.stdout))

    first = deps()
    assert first["version"] == "1.0" and set(first["content"]) == {"measured", "helper"}, first
    assert deps() == first  # control: the same bytes are the same identity
    # CI sets PYTHONDONTWRITEBYTECODE=1, which would leave no bytecode to prove the point.
    writes_bytecode = {k: v for k, v in env.items() if k != "PYTHONDONTWRITEBYTECODE"}
    subprocess.run([sys.executable, "-c", "import measured, helper"], check=True, env=writes_bytecode)
    assert (site / pyc).is_file() and deps() == first  # bytecode written on import is not identity
    (site / "measured/__init__.py").write_text("X = 2\n")  # patched at the same version
    patched = deps()
    assert patched["version"] == "1.0" and patched["content"]["measured"] != first["content"]["measured"]
    assert patched["content"]["helper"] == first["content"]["helper"]
    (site / "measured/extra.py").write_text("")  # a module not in RECORD still loads
    added = deps()
    assert added["content"]["measured"] != patched["content"]["measured"]
    (site / "helper/__init__.py").write_text("Y = 2\n")  # a requirement rebuilt
    assert deps()["content"]["helper"] != first["content"]["helper"]


def _js_package(store: Path, name: str, version: str, main: str) -> Path:
    d = store / f"{name}@{version}" / "node_modules" / name
    d.mkdir(parents=True)
    (d / "package.json").write_text(json.dumps({"name": name, "version": version, "main": "index.js"}))
    (d / "index.js").write_text(main)
    return d


_JS_DEPS = """
import { createRequire } from 'node:module';
const { jsMeasurementDeps } = await import(process.argv[1]);
const d = jsMeasurementDeps(createRequire(process.argv[2]));
console.log(JSON.stringify({ pw: d.playwright, core: d['playwright-core'], pw_sha: d.playwright_sha256, core_sha: d['playwright-core_sha256'] }));
"""


def test_js_measurement_deps_identify_playwright_by_installed_bytes(tmp_path: Path) -> None:
    """Codex's case 4285018563: a pnpm-patched Playwright keeps its version.
    A real pnpm-shaped install on disk (symlinked store directories), read by
    harness.mjs in a real node: a byte change in playwright-core at the same
    version moves only its digest; a file added to playwright moves playwright's;
    an untouched install reads the same digests twice (control)."""
    fe = tmp_path / "frontend"
    store = fe / "node_modules/.pnpm"
    pw = _js_package(store, "playwright", "1.0.0", "module.exports = require('playwright-core');\n")
    core = _js_package(store, "playwright-core", "1.0.0", "module.exports = { launch() {} };\n")
    (pw.parent / "playwright-core").symlink_to(core)  # pnpm links a dependency beside its dependent
    (fe / "node_modules/playwright").symlink_to(pw)
    (fe / "package.json").write_text("{}")

    def deps() -> dict[str, Any]:
        return _node_json(_JS_DEPS, (LAB / "harness.mjs").as_uri(), str(fe / "package.json"))

    first = deps()
    assert first["pw"] == "1.0.0" and first["core"] == "1.0.0" and len(first["core_sha"]) == 64, first
    assert deps() == first
    (core / "index.js").write_text("module.exports = { launch() { /* patched */ } };\n")
    patched = deps()
    assert patched["core"] == "1.0.0" and patched["core_sha"] != first["core_sha"], patched
    assert patched["pw_sha"] == first["pw_sha"]  # the other package is untouched
    (pw / "lib.js").write_text("")
    assert deps()["pw_sha"] != first["pw_sha"]


_SHELL_CHILD = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
import analyze
shell = analyze.analyzer_stamp(Path(sys.argv[3]))[1]["trace_processor_shell"]
tp = analyze.open_trace(Path(sys.argv[3]), shell)
print(json.dumps({"shell": shell, "ran": tp and tp.config.bin_path}))
"""
# what perfetto's trace processor is given, recorded rather than run
_TP = """
class TraceProcessorConfig:
    def __init__(self, bin_path=None, load_timeout=30):
        self.bin_path = bin_path


class TraceProcessor:
    def __init__(self, trace, config):
        self.config = config
"""


def test_the_analyzer_identifies_the_trace_processor_binary_by_its_bytes(tmp_path: Path) -> None:
    """perfetto verifies its pinned trace_processor_shell only when it downloads
    it, then runs the cached file unchecked. The analyzer hashes the binary it
    will run: a real perfetto-shaped package on disk resolves a real file, and
    the same path and size with other bytes is another identity; the same bytes
    read twice are one (control); no trace means no binary is used."""
    site = tmp_path / "site"
    shell = tmp_path / "prebuilts/trace_processor_shell-0123456789abcdef"
    shell.parent.mkdir(parents=True)
    shell.write_bytes(b"\x7fELF build A")
    plat = (
        "class PlatformDelegate:\n"
        "    def get_shell_path(self, bin_path=None, fetch_latest=False):\n"
        f"        return {str(shell)!r}\n"
    )
    files = {
        "perfetto/__init__.py": "",
        "perfetto/trace_processor/__init__.py": _TP,
        "perfetto/trace_processor/platform.py": plat,
    }
    _dist(site, "perfetto", "0.16", files)
    run = tmp_path / "run"
    run.mkdir()
    env = {**{k: v for k, v in os.environ.items() if k != "PYTHONPATH"}, "PYTHONPATH": str(site)}

    def ident() -> Any:
        argv = [sys.executable, "-c", _SHELL_CHILD, str(REPO), str(LAB), str(run)]
        out = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
        assert out.returncode == 0, out.stderr
        got = json.loads(out.stdout)
        # open_trace runs exactly the binary the stamp hashed
        assert got["ran"] == (got["shell"]["path"] if isinstance(got["shell"], dict) else None), got
        return got["shell"]

    assert ident() == "not used"
    (run / "trace.pftrace").write_bytes(b"")
    first = ident()
    assert first == {"path": str(shell.resolve()), "sha256": manifest.sha256_file(shell)}, first
    assert ident() == first
    shell.write_bytes(b"\x7fELF build B")  # same path, same size, other bytes
    assert ident()["sha256"] != first["sha256"]
    src = (LAB / "analyze.py").read_text(encoding="utf-8")
    assert 'tp = open_trace(run, started_as[1]["trace_processor_shell"])' in src


_ESBUILD_LOCK = """lockfileVersion: '9.0'

settings:
  autoInstallPeers: true
  excludeLinksFromLockfile: false

importers:

  .:
    dependencies:
      esbuild:
        specifier: 0.25.12
        version: 0.25.12

packages:

  esbuild@0.25.12:
    resolution: {integrity: sha512-bbPBYYrtZbkt6Os6FiTLCTFxvq4tt3JKall1vRwshA3fdVztsLAatFaZobhkBC8/BrPetoa0oksYoKXoG4ryJg==}
    engines: {node: '>=18'}
    hasBin: true

snapshots:

  esbuild@0.25.12: {}
"""


def _replace_file(path: Path, data: str | bytes) -> None:
    """Writes a new file in place of path, never through it: an installed file may
    be a hard link into the shared pnpm store and every worktree that linked it,
    so writing its bytes in place would edit them all (this happened once)."""
    path.unlink()
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_bytes(data)


def _install_esbuild(fe: Path) -> str:
    """pnpm's own install of esbuild into fe, from the lock above: its build step
    (allowBuilds) changes the package after fetching it, so it is an exempt
    package with the bytes a real install leaves. Installs as `up` does: from the
    registry when the global store lacks the tarball, which pnpm then adds to the
    store. Returns the pnpm used."""
    real = shutil.which("pnpm")
    if real is None:
        pytest.skip("UNAVAILABLE: no pnpm on PATH to install the fixture with")
    fe.mkdir(parents=True, exist_ok=True)
    (fe / "package.json").write_text(
        json.dumps(
            {"name": "fx", "version": "0.0.0", "packageManager": "pnpm@11.9.0", "dependencies": {"esbuild": "0.25.12"}}
        ),
        encoding="utf-8",
    )
    (fe / "pnpm-workspace.yaml").write_text("allowBuilds:\n  esbuild: true\n", encoding="utf-8")
    (fe / "pnpm-lock.yaml").write_text(_ESBUILD_LOCK, encoding="utf-8")
    subprocess.run(
        [real, "install", "--frozen-lockfile", "--package-import-method=copy"],
        cwd=fe,
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return real


def _runtime_stack(tmp: Path) -> tuple[Path, Path, Path, dict[str, Any]]:
    """A real stack layout on disk: a worktree whose frontend is a real pnpm
    install of esbuild (an exempt package: pnpm builds it), a real venv (its own
    interpreter) holding an installed distribution with RECORD hashes, and a
    Playwright-shaped browser install with a library and a resource pak."""
    wt = tmp / "wt"
    _repo(wt)
    (wt / ".gitignore").write_text("node_modules/\n")  # as the real repository ignores it
    _git(wt, "add", ".gitignore")
    _git(wt, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "ignore")
    _install_esbuild(wt / "apps/webui/frontend")
    venv = tmp / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    site = manifest.site_dirs(python)[0]
    _dist(site, "measured", "1.0", {"measured/__init__.py": "X = 1\n"})
    rev = tmp / "pw-browsers/chromium-1234/chrome-linux"
    rev.mkdir(parents=True)
    for name, data in (("chrome", b"launcher"), ("libchrome.so", b"code"), ("resources.pak", b"paks")):
        (rev / name).write_bytes(data)
    fix = tmp / "fixture"
    fix.mkdir()
    browser = {"executable": str(rev / "chrome"), "version": "149.0"}
    m = manifest.build(wt, fix, python, _node(), _git_exe(), browser, library_mode="local")
    state = {"worktree": str(wt), "git": _git_exe(), "browser": browser["executable"], "manifest": m}
    return wt, site, rev, {**state, "python": str(python)}


def test_runtime_trees_drift_when_installed_bytes_change_after_up(tmp_path: Path) -> None:
    """Codex's cases 4285184179 and 4285184186: after `up`, an edit inside
    site-packages, a file added to a node_modules package, or a change to the
    browser's library or resource pak (not only its launcher) is reported by
    code_drift under an unchanged lockfile and version. Controls: an untouched
    stack does not drift, nor does bytecode the engine writes, nor vite's
    optimizer cache, nor a content tree's bytes restored."""
    wt, site, rev, state = _runtime_stack(tmp_path)
    m = state["manifest"]
    assert set(m["runtime"]) == {f"site:{site}", "node_modules", "browser"}, m["runtime"]
    assert m["runtime"]["browser"]["root"] == str(rev.parent.resolve())
    # the compared identity is the whole install's content, launcher and all
    assert m["browser_sha256"] == manifest.tree_fingerprint(rev.parent, content=True)
    assert manifest.code_drift(state) == []  # control
    (site / "measured/__pycache__").mkdir()
    (site / "measured/__pycache__/__init__.cpython-311.pyc").write_bytes(b"bytecode")
    (wt / "apps/webui/frontend/node_modules/.vite").mkdir()
    (wt / "apps/webui/frontend/node_modules/.vite/deps.js").write_text("prebundled")
    assert manifest.code_drift(state) == []  # caches the running stack writes
    init = site / "measured/__init__.py"
    init.write_text("X = 2\n")
    assert manifest.code_drift(state) == [f"runtime:site:{site}"]
    init.write_text("X = 1\n")
    assert manifest.code_drift(state) == []  # content, not stat: the same bytes are the same tree
    pkg = wt / "apps/webui/frontend/node_modules/.pnpm/esbuild@0.25.12/node_modules/esbuild"
    (pkg / "extra.js").write_text("")
    assert manifest.code_drift(state) == ["exempt_content", "runtime:node_modules"]
    (pkg / "extra.js").unlink()
    (rev / "resources.pak").write_bytes(b"other")
    assert manifest.code_drift(state) == ["runtime:browser"]


def test_the_browser_identity_covers_its_whole_install(tmp_path: Path) -> None:
    """browser_sha256 is the install directory's content, so two installs whose
    launchers match but whose library differs never compare; browser_root
    finds that directory for Playwright, a macOS bundle and a system install,
    and falls back to the executable alone rather than a shared bin directory."""
    pw = tmp_path / "pw/chromium-1228/chrome-linux64"
    pw.mkdir(parents=True)
    (pw / "chrome").write_bytes(b"launcher")
    (pw / "libEGL.so").write_bytes(b"one")
    assert manifest.browser_root(pw / "chrome") == pw.parent.resolve()
    first = manifest.tree_fingerprint(manifest.browser_root(pw / "chrome"), content=True)
    (pw / "libEGL.so").write_bytes(b"two")
    assert manifest.tree_fingerprint(manifest.browser_root(pw / "chrome"), content=True) != first
    app = tmp_path / "mac/Chromium.app/Contents/MacOS"
    app.mkdir(parents=True)
    (app / "Chromium").write_bytes(b"x")
    assert manifest.browser_root(app / "Chromium") == (tmp_path / "mac/Chromium.app").resolve()
    system = tmp_path / "opt/google/chrome"
    system.mkdir(parents=True)
    (system / "chrome").write_bytes(b"x")
    (system / "resources.pak").write_bytes(b"x")
    assert manifest.browser_root(system / "chrome") == system.resolve()
    bare = tmp_path / "bin"
    bare.mkdir()
    (bare / "chrome").write_bytes(b"x")
    (bare / "other-tool").write_bytes(b"x")
    assert manifest.browser_root(bare / "chrome") == (bare / "chrome").resolve()


def test_up_refuses_installs_that_differ_from_what_the_lock_installed(tmp_path: Path) -> None:
    """Measured: neither `uv sync --locked` nor `pnpm install --frozen-lockfile`
    repairs an installed file edited in place (both report it up to date), so
    `up` checks the installed bytes itself and refuses. Python: a file differing
    from its RECORD hash, or a module no distribution owns. (The node side is
    checked by a real pnpm install in the test below, not by a fake layout.)
    Control: the clean stack builds (the shared setup)."""
    wt, site, rev, state = _runtime_stack(tmp_path)
    fix, browser = tmp_path / "fixture", {"executable": str(rev / "chrome"), "version": "149.0"}
    python = Path(state["python"])

    def build() -> None:
        manifest.build(wt, fix, python, _node(), _git_exe(), browser, library_mode="local")

    (site / "measured/__init__.py").write_text("X = 2\n")
    with pytest.raises(ValueError, match=r"measured/__init__.py differs from its RECORD"):
        build()
    (site / "measured/__init__.py").write_text("X = 1\n")
    (site / "injected.pth").write_text("import os\n")
    with pytest.raises(ValueError, match=r"injected.pth is owned by no installed distribution"):
        build()
    (site / "injected.pth").unlink()
    build()  # repaired: builds again


_PNPM_STATUS = """[ERR_PNPM_MODIFIED_DEPENDENCY] Packages in the store have been mutated

These packages are modified:
esbuild@0.21.5
esbuild@0.25.12
signalsmith-stretch@1.3.2(patch_hash=0c08dbce10be884c30a97ea87c0e6b9d12b5c0ea5632e06b1eda98dacde379cb)

You can run pnpm install --force to refetch the modified packages
"""


def _install_not_of_this_lock(frontend: Path) -> str | None:
    """Why the node_modules on disk is not an install of frontend/pnpm-lock.yaml,
    or None when it is. pnpm writes the lock it installed to
    node_modules/.pnpm/lock.yaml; a persistent runner can keep a node_modules an
    earlier job installed from a different lockfile, and checking that install
    against this lock measures the runner, not the code."""
    installed = frontend / "node_modules/.pnpm/lock.yaml"
    if not installed.is_file():
        return f"UNAVAILABLE: {installed} is missing, so node_modules is not an install of this pnpm-lock.yaml"
    if installed.read_bytes() != (frontend / "pnpm-lock.yaml").read_bytes():
        return f"UNAVAILABLE: {installed} differs from pnpm-lock.yaml, so node_modules is not an install of this lock"
    orphans = _orphan_store_dirs(frontend / "node_modules")
    if orphans:
        shown = ", ".join(orphans[:3]) + (f" and {len(orphans) - 3} more" if len(orphans) > 3 else "")
        return (
            f"UNAVAILABLE: node_modules/.pnpm holds {shown}, which no package of this lock links to "
            "(left by an earlier install of another lock), so node_modules is not only an install of this lock"
        )
    stale = _stale_hidden_hoist(frontend / "node_modules")
    if stale:
        shown = ", ".join(stale[:3]) + (f" and {len(stale) - 3} more" if len(stale) > 3 else "")
        return (
            f"UNAVAILABLE: node_modules/.pnpm/node_modules (pnpm's hidden hoist) differs from the "
            f"hoistedDependencies pnpm recorded in node_modules/.modules.yaml: {shown} "
            "(left by an install of another lock), so node_modules is not only an install of this lock"
        )
    return None


def _stale_hidden_hoist(nm: Path) -> list[str]:
    """How the hidden hoist on disk (the links in node_modules/.pnpm/node_modules)
    differs from pnpm's own record of what it hoisted privately
    (hoistedDependencies in node_modules/.modules.yaml): a link the record lacks,
    a recorded link that is missing, or a link into another version's store
    directory. Only the hoist's links are compared; package files are not, so a
    modified package still fails the install check."""
    hoist = nm / ".pnpm/node_modules"
    record = nm / ".modules.yaml"
    hoisted: dict = {}  # no record: pnpm hoisted nothing, so any hoist link is stale
    if record.is_file():
        try:
            hoisted = json.loads(record.read_text(encoding="utf-8")).get("hoistedDependencies") or {}
        except (ValueError, AttributeError) as e:  # pnpm 11 writes it as JSON
            return [f"{record.name} is unreadable ({e})"]
    want: dict[str, str] = {}  # alias -> store directory prefix of its depPath
    for dep_path, aliases in hoisted.items():
        for alias, kind in (aliases or {}).items():
            if kind == "private":
                want[alias] = dep_path.split("(")[0].replace("/", "+")
    have: dict[str, str] = {}
    for link in _symlinks(hoist):
        target = Path(os.path.normpath(link.parent / os.readlink(link)))
        try:
            have[link.relative_to(hoist).as_posix()] = target.relative_to(nm / ".pnpm").parts[0]
        except (ValueError, IndexError):
            have[link.relative_to(hoist).as_posix()] = str(target)
    out = [f"{a} is not in the record" for a in sorted(have.keys() - want.keys())]
    out += [f"{a} is missing" for a in sorted(want.keys() - have.keys())]
    out += [
        f"{a} links to {have[a]}, not {want[a]}"
        for a in sorted(want.keys() & have.keys())
        if have[a] != want[a] and not have[a].startswith(want[a] + "_")
    ]
    return out


def _symlinks(d: Path) -> list[Path]:
    """The symlinks in a node_modules directory, one level into @scope directories."""
    if not d.is_dir():
        return []
    out = []
    for e in sorted(d.iterdir()):
        if e.is_symlink():
            out.append(e)
        elif e.name.startswith("@") and e.is_dir():
            out += [s for s in sorted(e.iterdir()) if s.is_symlink()]
    return out


def _orphan_store_dirs(nm: Path) -> list[str]:
    """The .pnpm virtual-store directories nothing reaches from the importer's own
    links: pnpm keeps a package's dependencies as links beside it, so every
    package of the installed lock is reached by following them, and a directory
    that is not was left by an install of another lock (a frozen install of a new
    lock on a persistent runner can leave the old one's peer variants behind)."""
    store = nm / ".pnpm"

    def store_dir(link: Path) -> str | None:
        target = Path(os.path.normpath(link.parent / os.readlink(link)))
        try:
            return target.relative_to(store).parts[0]
        except (ValueError, IndexError):
            return None  # a link outside the virtual store (a workspace package)

    seen: set[str] = set()
    todo = [d for link in _symlinks(nm) if (d := store_dir(link))]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        todo += [d for link in _symlinks(store / name / "node_modules") if (d := store_dir(link))]
    return sorted(
        e.name
        for e in store.iterdir()
        if e.is_dir() and not e.is_symlink() and e.name != "node_modules" and not e.name.startswith(".")
        if e.name not in seen
    )


@pytest.mark.parametrize(
    ("installed", "expect"),
    [("lock-a\n", None), ("lock-b\n", "differs from pnpm-lock.yaml"), (None, "is missing")],
)
def test_the_install_precondition_runs_only_on_an_install_of_this_lock(
    tmp_path: Path, installed: str | None, expect: str | None
) -> None:
    (tmp_path / "pnpm-lock.yaml").write_text("lock-a\n", encoding="utf-8")
    if installed is not None:
        (tmp_path / "node_modules/.pnpm").mkdir(parents=True)
        (tmp_path / "node_modules/.pnpm/lock.yaml").write_text(installed, encoding="utf-8")
    reason = _install_not_of_this_lock(tmp_path)
    if expect is None:
        assert reason is None
    elif expect is not None:
        assert reason is not None and expect in reason, reason


def test_the_install_precondition_refuses_a_store_dir_another_lock_left(tmp_path: Path) -> None:
    """Seen on a persistent Linux runner: node_modules/.pnpm/lock.yaml is this lock,
    yet a peer variant an earlier lock installed (@babel+core@7.29.7_supports-color@10.2.2)
    is still in .pnpm, reached by no link, and the install check rightly reports
    its files as added. That is the runner's state, not the code, so the
    precondition names it. Control: the same layout without it is an install of the lock."""
    nm = tmp_path / "node_modules"
    store = nm / ".pnpm"
    (tmp_path / "pnpm-lock.yaml").write_text("lock-a\n", encoding="utf-8")
    store.mkdir(parents=True)
    (store / "lock.yaml").write_text("lock-a\n", encoding="utf-8")
    for d, pkg in (("@babel+core@7.29.7", "@babel/core"), ("ms@2.1.3", "ms")):
        (store / d / "node_modules" / pkg).mkdir(parents=True)
    (nm / "@babel").mkdir()
    (nm / "@babel/core").symlink_to(Path("../.pnpm/@babel+core@7.29.7/node_modules/@babel/core"))
    (store / "@babel+core@7.29.7/node_modules/ms").symlink_to(Path("../../ms@2.1.3/node_modules/ms"))
    (store / "node_modules").mkdir()  # pnpm's hoisted links, not a package
    assert _install_not_of_this_lock(tmp_path) is None  # control: ms is reached through @babel/core
    orphan = store / "@babel+core@7.29.7_supports-color@10.2.2/node_modules/@babel/core"
    orphan.mkdir(parents=True)
    reason = _install_not_of_this_lock(tmp_path)
    assert reason is not None and "@babel+core@7.29.7_supports-color@10.2.2, which no package" in reason, reason


def test_the_install_precondition_refuses_a_hidden_hoist_another_lock_left(tmp_path: Path) -> None:
    """Seen on agbox3-9 (nightly run 50216787854, shard 3): .pnpm/lock.yaml is this
    lock, yet the hidden hoist (node_modules/.pnpm/node_modules) still holds the
    previous lock's links, so the install check reported @rolldown/pluginutils
    removed and fdir changed. pnpm records what it hoisted in .modules.yaml, so the
    precondition compares the hoist with that record. Control: a hoist that
    matches the record is an install of the lock."""
    nm = tmp_path / "node_modules"
    store = nm / ".pnpm"
    (tmp_path / "pnpm-lock.yaml").write_text("lock-a\n", encoding="utf-8")
    store.mkdir(parents=True)
    (store / "lock.yaml").write_text("lock-a\n", encoding="utf-8")
    for d, pkg in (
        ("vite@7.0.0", "vite"),
        ("fdir@6.5.0_picomatch@4.0.3", "fdir"),
        ("@types+estree@1.0.8", "@types/estree"),
    ):
        (store / d / "node_modules" / pkg).mkdir(parents=True)
    (nm / "vite").symlink_to(Path(".pnpm/vite@7.0.0/node_modules/vite"))
    for d, pkg in (("fdir@6.5.0_picomatch@4.0.3", "fdir"), ("@types+estree@1.0.8", "@types/estree")):
        (store / "vite@7.0.0/node_modules" / pkg).parent.mkdir(parents=True, exist_ok=True)
        (store / "vite@7.0.0/node_modules" / pkg).symlink_to(
            Path(os.path.relpath(store / d / "node_modules" / pkg, (store / "vite@7.0.0/node_modules" / pkg).parent))
        )
    hoist = store / "node_modules"
    (hoist / "@types").mkdir(parents=True)
    (hoist / "fdir").symlink_to(Path("../fdir@6.5.0_picomatch@4.0.3/node_modules/fdir"))
    (hoist / "@types/estree").symlink_to(Path("../../@types+estree@1.0.8/node_modules/@types/estree"))
    record = {
        "hoistedDependencies": {
            "fdir@6.5.0(picomatch@4.0.3)": {"fdir": "private"},
            "@types/estree@1.0.8": {"@types/estree": "private"},
        }
    }
    (nm / ".modules.yaml").write_text(json.dumps(record), encoding="utf-8")
    assert _install_not_of_this_lock(tmp_path) is None  # control: the hoist matches pnpm's record
    # the previous lock's hoist: fdir at another version, a link this lock does not hoist
    record["hoistedDependencies"] = {
        "fdir@6.4.0(picomatch@4.0.3)": {"fdir": "private"},
        "@types/estree@1.0.8": {"@types/estree": "private"},
        "@rolldown/pluginutils@1.0.0": {"@rolldown/pluginutils": "private"},
    }
    (nm / ".modules.yaml").write_text(json.dumps(record), encoding="utf-8")
    reason = _install_not_of_this_lock(tmp_path)
    assert reason is not None and "hidden hoist" in reason, reason
    assert "@rolldown/pluginutils is missing" in reason and "fdir links to fdir@6.5.0_picomatch@4.0.3" in reason, reason


def test_pnpm_store_status_is_read_against_the_worktrees_own_build_and_patch_config(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """`pnpm store status` (real output captured from this repo's install)
    reports the packages pnpm itself built or patched as mutated; the
    worktree's tracked pnpm-workspace.yaml names exactly those, so they are
    exempt and anything else is a modification. Control: the real worktree's
    installs pass the whole check."""
    ws = (REPO / "apps/webui/frontend/pnpm-workspace.yaml").read_text(encoding="utf-8")
    exempt = manifest.pnpm_exempt(ws)
    assert {"esbuild", "signalsmith-stretch"} <= exempt and "ms" not in exempt, exempt
    modified = manifest.pnpm_modified(_PNPM_STATUS)
    assert modified[:2] == ["esbuild@0.21.5", "esbuild@0.25.12"] and len(modified) == 3
    assert manifest.pnpm_modified("Packages in the store are untouched\n") == []
    edited = manifest.pnpm_modified(_PNPM_STATUS.replace("esbuild@0.25.12", "ms@2.1.3"))
    assert [p for p in edited if manifest._package_name(p) not in exempt] == ["ms@2.1.3"]
    # a patch hash does not exempt a package: only the worktree's own patchedDependencies do
    rogue = manifest.pnpm_modified("These packages are modified:\nfoo@1.0.0(patch_hash=ab12)\n")
    assert rogue == ["foo@1.0.0(patch_hash=ab12)"] and manifest._package_name(rogue[0]) not in exempt
    assert manifest._package_name("@storybook+csf-plugin@10.5.10_esbuild@0.21.5") == "@storybook/csf-plugin"
    if not (REPO / "apps/webui/frontend/node_modules").is_dir():
        pytest.skip("UNAVAILABLE: this checkout has no node_modules to check")
    stale = _install_not_of_this_lock(REPO / "apps/webui/frontend")
    if stale is not None:
        pytest.skip(stale)
    sites = manifest.site_dirs(REPO / ".venv/bin/python")
    assert manifest.install_problems(REPO, sites, shutil.which("pnpm"), tmp_path_factory.mktemp("baselines")) == []


_PNPM_LOCK = """lockfileVersion: '9.0'

settings:
  autoInstallPeers: true
  excludeLinksFromLockfile: false

importers:

  .:
    dependencies:
      ms:
        specifier: 2.1.3
        version: 2.1.3

packages:

  ms@2.1.3:
    resolution: {integrity: sha512-6FlzubTLZG3J2a/NVCAleEhjzq5oxgHyaCU9yYXvcLsvoVaHJq/s5xXI6/XXP6tz7R9xAOtHnSO/tXtF3WRTlA==}

snapshots:

  ms@2.1.3: {}
"""


def _real_ms_install(tmp_path: Path, mode: str) -> tuple[Path, Path, str]:
    """A worktree whose frontend holds a real pnpm 11 install of ms from the
    lockfile, in the given import method. Returns (wt, frontend, pnpm). The
    install runs as `up` does, and adds nothing to the global store that it lacks."""
    real = shutil.which("pnpm")
    if real is None:
        pytest.skip("UNAVAILABLE: no pnpm on PATH to install the fixture with")
    wt = tmp_path / "wt"
    fe = wt / "apps/webui/frontend"
    fe.mkdir(parents=True)
    (fe / "package.json").write_text(
        json.dumps(
            {"name": "fx", "version": "0.0.0", "packageManager": "pnpm@11.9.0", "dependencies": {"ms": "2.1.3"}}
        ),
        encoding="utf-8",
    )
    (fe / "pnpm-lock.yaml").write_text(_PNPM_LOCK, encoding="utf-8")
    subprocess.run(
        [real, "install", "--frozen-lockfile", f"--package-import-method={mode}"],
        cwd=fe,
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return wt, fe, real


@pytest.mark.parametrize("mode", ["copy", "clone"])
def test_a_real_pnpm_install_is_checked_by_content_under_copy_and_clone_imports(tmp_path: Path, mode: str) -> None:
    """Codex's case 4285618419: pnpm's default `auto` clones on APFS and Btrfs,
    and a copy install has link count 1, so a hard-link rule refuses every
    `up` there. The check is pnpm's own store index instead, which hashes each
    installed file whatever the import method. A real pnpm 11 install of ms
    from the lockfile, in this filesystem's copy and clone modes (both leave
    link count 1 here): the untouched install passes (control), and an
    in-place edit is refused by name. The edit is made to the fixture's own copy;
    pnpm may add a missing tarball to the global store, never change an entry."""
    wt, fe, real = _real_ms_install(tmp_path, mode)
    ms = fe / "node_modules/ms/index.js"
    assert ms.is_file() and ms.stat().st_nlink == 1, "this filesystem's copy/clone import leaves no hard links"
    baselines = tmp_path / "baselines"
    assert manifest.install_problems(wt, [], real, baselines) == []  # control: the untouched install passes
    _replace_file(ms, ms.read_bytes() + b"// edited in place\n")
    problems = manifest.install_problems(wt, [], real, baselines)
    assert problems == ["node_modules: ms@2.1.3 was modified after pnpm fetched it"], problems


def test_a_file_present_before_the_first_check_is_refused_not_recorded(tmp_path: Path) -> None:
    """The first check must not bless the tree it is given: the reference is a
    clean install of the lock (seed_listing), never the tree being checked. A
    file added under an installed package before the first check is refused by
    its path; once removed, the same tree passes (control)."""
    wt, fe, real = _real_ms_install(tmp_path, "copy")
    planted = fe / "node_modules/.pnpm/ms@2.1.3/node_modules/ms/planted.js"
    planted.write_text("// present before the first check\n", encoding="utf-8")
    baselines = tmp_path / "baselines"
    assert manifest.install_problems(wt, [], real, baselines) == [
        "node_modules: .pnpm/ms@2.1.3/node_modules/ms/planted.js was added since the clean install of the lock"
    ]
    planted.unlink()
    assert manifest.install_problems(wt, [], real, baselines) == []  # control: the clean install passes


def test_a_file_added_under_an_installed_package_is_named_against_the_baseline(tmp_path: Path) -> None:
    """Measured here: `pnpm store status` reports an edited or deleted file of an
    installed package, but says "Packages in the store are untouched", exit 0,
    for a file ADDED under node_modules/.pnpm (copy import). The install
    baseline is what sees it: the clean install passes (control) and records the
    baseline; a file added under the package is refused by its path, and the
    same tree passes again once the file is removed (the baseline still holds)."""
    wt, fe, real = _real_ms_install(tmp_path, "copy")
    baselines = tmp_path / "baselines"
    assert manifest.install_problems(wt, [], real, baselines) == []  # control, and the baseline is recorded
    extra = fe / "node_modules/.pnpm/ms@2.1.3/node_modules/ms/extra.js"
    extra.write_text("// added\n", encoding="utf-8")
    assert manifest.install_problems(wt, [], real, baselines) == [
        "node_modules: .pnpm/ms@2.1.3/node_modules/ms/extra.js was added since the clean install of the lock"
    ]
    extra.unlink()
    assert manifest.install_problems(wt, [], real, baselines) == []  # the baseline holds once the file is gone


def test_a_failed_store_status_refuses_rather_than_passing(tmp_path: Path) -> None:
    """pnpm store status that fails without naming a modified package verifies
    nothing, so it is a refusal. Real pnpm, real failure: the install's own
    state file (node_modules/.modules.yaml, which store status reads for the
    store) is cut short, and pnpm exits 1 with a YAML error and no modified
    list. The control restores the file, and the same install then passes."""
    wt, fe, real = _real_ms_install(tmp_path, "copy")
    baselines = tmp_path / "baselines"
    state = fe / "node_modules/.modules.yaml"
    intact = state.read_bytes()
    assert manifest.install_problems(wt, [], real, baselines) == []  # control: the intact install passes
    state.write_bytes(b"this: [is\n  not yaml")
    assert manifest.install_problems(wt, [], real, baselines) == [
        "node_modules: pnpm store status failed (exit 1), so nothing is verified"
    ]
    state.write_bytes(intact)
    assert manifest.install_problems(wt, [], real, baselines) == []


def test_built_and_patched_packages_are_pinned_by_content_across_stacks_and_drift(tmp_path: Path) -> None:
    """Codex's case 4285618430, on a real pnpm build: esbuild, an exempt package
    whose bytes differ from the store's, is pinned as a dependency's identity
    (exempt_content). Two stacks on one lock compare equal (control). The same
    lock with different esbuild bytes is refused by name. A different lock with
    the same bytes difference is measured and reported as a dependency
    difference, naming the pnpm lock and exempt_content. An edit after `up`
    drifts as exempt_content at the next check."""
    stacks = []
    for name in ("a", "b"):
        wt, _site, _rev, state = _runtime_stack(tmp_path / name)
        browser = {"executable": state["browser"], "version": "149.0"}
        m = manifest.build(
            wt, tmp_path / name / "fixture", Path(state["python"]), _node(), _git_exe(), browser, library_mode="local"
        )
        stacks.append({**state, "manifest": m})
    a, b = stacks
    assert a["manifest"]["exempt_content"] == b["manifest"]["exempt_content"]  # control: the same bytes compare
    assert manifest.code_drift(a) == [] and manifest.code_drift(b) == []
    fe_b = Path(b["worktree"]) / "apps/webui/frontend"
    esb_b = fe_b / "node_modules/.pnpm/esbuild@0.25.12/node_modules/esbuild/install.js"
    _replace_file(esb_b, esb_b.read_text(encoding="utf-8") + "// built differently\n")
    b_exempt = manifest.exempt_content(Path(b["worktree"]))
    why, _deps = manifest.verdict(a["manifest"], {**b["manifest"], "exempt_content": b_exempt})
    assert why == (
        "stack manifests differ in exempt_content with the same pnpm lock (one lock builds the same packages)"
    ), why
    lock_b = fe_b / "pnpm-lock.yaml"
    lock_b.write_text(lock_b.read_text(encoding="utf-8") + "# another lock\n", encoding="utf-8")
    why, deps = manifest.verdict(
        a["manifest"], {**b["manifest"], "pnpm_lock": manifest.sha256_file(lock_b), "exempt_content": b_exempt}
    )
    assert why is None and deps == ["pnpm_lock", "exempt_content"], (why, deps)
    # the venv's own files are pinned by content too, and drift after `up` like the rest
    site = Path(a["python"]).parents[1] / "lib/python3.11/site-packages"
    site.mkdir(parents=True, exist_ok=True)
    before = manifest.pinned_content([site])
    (site / "_virtualenv.pth").write_text("import _virtualenv\n", encoding="utf-8")
    assert manifest.pinned_content([site]) != before
    a_esbuild = (
        Path(a["worktree"]) / "apps/webui/frontend/node_modules/.pnpm/esbuild@0.25.12/node_modules/esbuild/install.js"
    )
    _replace_file(a_esbuild, "binary build 3\n")
    assert manifest.code_drift(a) == [
        "exempt_content",
        "pinned_content",
        "runtime:node_modules",
        f"runtime:site:{site}",
    ], manifest.code_drift(a)


def test_exempt_content_ignores_the_build_time_bin_shims_a_cached_install_lacks(tmp_path: Path) -> None:
    """Seen on a Linux runner with a fresh pnpm store: the first install runs
    esbuild's build, which leaves the package's own node_modules/.bin/esbuild
    shim; the second is restored from pnpm's side-effects cache without it. The
    built bytes are the same, so exempt_content is the same. Control: a changed
    file of the package itself is still a different exempt_content."""

    def worktree(name: str, shim: bool) -> tuple[Path, Path]:
        wt = tmp_path / name
        fe = wt / "apps/webui/frontend"
        pkg = fe / "node_modules/.pnpm/esbuild@0.25.12/node_modules/esbuild"
        (pkg / "bin").mkdir(parents=True)
        (fe / "pnpm-workspace.yaml").write_text("allowBuilds:\n  esbuild: true\n", encoding="utf-8")
        (pkg / "install.js").write_text("built\n", encoding="utf-8")
        (pkg / "bin/esbuild").write_bytes(b"native")
        if shim:
            (pkg / "node_modules/.bin").mkdir(parents=True)
            (pkg / "node_modules/.bin/esbuild").write_text("#!/bin/sh\n", encoding="utf-8")
        return wt, pkg

    built, _ = worktree("built", shim=True)
    cached, pkg = worktree("cached", shim=False)
    assert manifest.exempt_content(built) == manifest.exempt_content(cached)
    (pkg / "install.js").write_text("built differently\n", encoding="utf-8")
    assert manifest.exempt_content(built) != manifest.exempt_content(cached)  # control


def test_up_measures_the_node_it_holds_to_the_launched_worktrees_floor() -> None:
    """Codex's case 4285493374, on the manifest side of `up`: core's _node(fe)
    checks the launched worktree's engines.node floor, and the node `up` hands
    to browser_identity and the manifest must be that same checked node. Every
    _node call in stack.py names a frontend (a bare call is the harness
    checkout's floor, and now a TypeError `up` would not even report), and the
    one in cmd_up names the target's vite root and feeds both uses."""
    import ast

    tree = ast.parse((LAB / "stack.py").read_text(encoding="utf-8"))
    calls = [
        n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_node"
    ]
    assert len(calls) >= 2, "the probe finds stack.py's _node calls"
    assert all(len(c.args) == 1 and not c.keywords for c in calls), [ast.unparse(c) for c in calls]
    up = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "cmd_up")
    src = ast.unparse(up)
    assert "node = _node(vite_root(wt))" in src
    assert "stack_manifest.browser_identity(node, a.chrome)" in src
    assert "stack_manifest.build(wt, data, venv_python(wt), node, git, browser" in src


# probe: begin (the patching probe; its own pattern and controls are not scanned)
_PATCHING = re.compile(
    r"monkeypatch|mock\.patch|unittest\.mock|\bsetattr\(|os\.putenv|os\.environ\[[^\]]*\]\s*=(?!=)"
    r"|os\.environ\.(?:update|pop|setdefault|clear)\(|del\s+os\.environ"
)


def _patching_in(tests: Path) -> tuple[list[str], set[tuple[str, str]]]:
    """(the perflab test files scanned, each (file, function) that patches the
    process or its environment). This file is scanned up to its probe."""
    scanned, found = [], set()
    for f in sorted(tests.glob("*perflab*.py")):
        src = f.read_text(encoding="utf-8")
        if "# probe: begin" in src:
            src = src[: src.index("# probe: begin")]
        scanned.append(f.name)
        for m in _PATCHING.finditer(src):
            fn = re.findall(r"\ndef (\w+)", src[: m.start()])
            found.add((f.name, fn[-1] if fn else "<module>"))
    return scanned, found


_SYNTHETIC_PATCHES = (
    'monkeypatch.setenv("GIT_DIR", "x")',
    'with mock.patch("os.getcwd"): pass',
    "from unittest.mock import patch",
    'setattr(module, "name", 1)',
    'os.putenv("A", "1")',
    'os.environ["A"] = "1"',
    'os.environ.update({"A": "1"})',
    'os.environ.pop("A")',
    'del os.environ["A"]',
)
_SYNTHETIC_READS = ('os.environ["PATH"]', 'os.environ.get("A")', 'assert os.environ["A"] == "1"', "dict(os.environ)")


def test_no_perflab_test_patches_the_process_or_its_environment(tmp_path: Path) -> None:
    """AGENTS.md "No mocks and locked real fixtures": no monkeypatch, mock.patch,
    setattr or os.environ mutation in any perflab test, with no exemption; an
    environment under test goes to a real child process as an explicit env.
    No real instance remains to show the probe can say yes, so it is run on a
    synthetic test file holding each form (found, each in its own function)
    and on environment reads (not found), then on the real tests."""
    for i, line in enumerate(_SYNTHETIC_PATCHES):
        (tmp_path / f"test_perflab_p{i}.py").write_text(f"import os\n\ndef test_{i}():\n    {line}\n")
    (tmp_path / "test_perflab_reads.py").write_text(
        "import os\n\n" + "".join(f"def test_r{i}():\n    {r}\n\n" for i, r in enumerate(_SYNTHETIC_READS))
    )
    _, found = _patching_in(tmp_path)
    assert found == {(f"test_perflab_p{i}.py", f"test_{i}") for i in range(len(_SYNTHETIC_PATCHES))}, found
    scanned, found = _patching_in(Path(__file__).resolve().parent)
    assert {"test_perflab_manifest.py", "test_perflab_stack_ab.py", "test_perflab_ledger.py"} <= set(scanned), scanned
    assert found == set(), found


# probe: end
# /proc/cpuinfo inputs. x86_64-xeon.txt is the first two processor blocks of a
# real Linux x86_64 host's /proc/cpuinfo, verbatim. The arm64 files follow the
# format arch/arm64/kernel/cpuinfo.c prints (Raspberry Pi kernels append the
# Hardware, Revision, Serial and Model lines) with the MIDR fields of the named
# cores; they were not captured from a device, except arm64-apple-vm.txt, which
# is the ci arm64 runner's block from a pytest failure, repeated for its six cores.
_CPUINFO = Path(__file__).resolve().parent / "perflab_cpuinfo"
_N1 = "implementer 0x41 architecture 8 variant 0x3 part 0xd0c"
_A55 = "implementer 0x41 architecture 8 variant 0x2 part 0xd05"
_A76 = "implementer 0x41 architecture 8 variant 0x4 part 0xd0b"
_A72 = "implementer 0x41 architecture 8 variant 0x0 part 0xd08"


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("x86_64-xeon.txt", "Intel(R) Xeon(R) Processor @ 2.10GHz"),
        ("arm64-neoverse-n1.txt", f"ARM {_N1} x4"),
        ("arm64-big-little.txt", f"ARM {_A55} x4 + {_A76} x4"),
        ("arm64-raspberry-pi-4.txt", f"ARM {_A72} x4 (Raspberry Pi 4 Model B Rev 1.4)"),
        ("arm64-missing-fields.txt", None),
        # the ci arm64 runner (an Apple Virtualization guest): six cores, implementer 0x61, part 0x000
        ("arm64-apple-vm.txt", "ARM implementer 0x61 architecture 8 variant 0x0 part 0x000 x6"),
    ],
)
def test_cpu_identity_parses_real_cpuinfo_layouts(fixture: str, expected: str | None) -> None:
    """Codex's case: Linux ARM prints no model name, only the implementer,
    architecture, variant and part, so the identity is built from those; a
    big.LITTLE SoC is both clusters; a board's Serial never enters it; a
    listing naming nothing reads None (recorded UNKNOWN), never a guess."""
    assert manifest.cpu_model_from_cpuinfo((_CPUINFO / fixture).read_text(encoding="utf-8")) == expected


def test_arm_cpu_identity_is_one_form_from_cpuinfo_or_sysfs() -> None:
    """The sysfs fallback (midr_el1, read when /proc/cpuinfo names nothing)
    gives the identity /proc/cpuinfo gives for the same cores, in any CPU
    order; another core part is another identity; a malformed value is None."""
    n1 = manifest.cpu_model_from_cpuinfo((_CPUINFO / "arm64-neoverse-n1.txt").read_text(encoding="utf-8"))
    assert manifest.cpu_model_from_midr(["0x00000000413fd0c1\n"] * 4) == n1
    big_little = manifest.cpu_model_from_cpuinfo((_CPUINFO / "arm64-big-little.txt").read_text(encoding="utf-8"))
    assert manifest.cpu_model_from_midr(["0x414fd0b0", "0x412fd050"] * 4) == big_little
    assert manifest.cpu_model_from_midr(["0x413fd0d1"] * 4) != n1  # Neoverse-V1 is another machine class
    assert manifest.cpu_model_from_midr([]) is None and manifest.cpu_model_from_midr(["garbage"]) is None
    broken = (_CPUINFO / "arm64-neoverse-n1.txt").read_text(encoding="utf-8").replace("0xd0c", "N1", 1)
    assert manifest.cpu_model_from_cpuinfo(broken) is None


def test_an_unreadable_host_field_is_recorded_unknown_and_never_compares() -> None:
    """A host whose CPU (or any host field) no source names still gets a
    manifest, so `stack.py up` runs there; the field is UNKNOWN with why, and
    every comparison involving it is UNKNOWN, two unknown hosts included.
    Control: this real host measures every field, and equal manifests compare."""
    real = manifest.host_fields()
    assert not [k for k, v in real.items() if isinstance(v, str) and v.startswith(manifest.UNKNOWN)], real
    blind = manifest.host_fields({**real, "host_cpu_model": None, "host_machine": ""})
    assert blind["host_cpu_model"] == "UNKNOWN: host_cpu_model could not be read on this host"
    assert blind["host_machine"].startswith(manifest.UNKNOWN) and blind["host_cpus"] == real["host_cpus"]
    known, unknown = _m(**real), _m(**blind)
    assert manifest.verdict(known, known) == (None, [])
    why = "stack manifest could not measure host_machine, host_cpu_model on its host"
    assert manifest.verdict(unknown, unknown) == (f"first capture: {why}", [])
    assert manifest.verdict(known, unknown) == (f"second capture: {why}", [])


def test_the_manifest_dirty_state_is_the_stack_tree_identity(tmp_path: Path) -> None:
    """manifest.dirty_digest (build, code_drift, `manifest.py drift`) and
    stack.tree_identity (`up`, verify, the capture revision) apply one rule
    to files outside the index: a gitignored native module a process loads
    makes the tree dirty for both, and an untracked note neither counts. Each
    state is checked on a real worktree; the clean tree is the control."""
    stack = _load("stack")
    git = _git_exe()
    wt = tmp_path / "wt"
    _repo(wt)
    (wt / ".gitignore").write_text("*.so\n")
    _git(wt, "add", ".gitignore")
    _git(wt, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "ignore")

    def agree() -> str | bool:
        tree = stack.tree_identity(wt)
        dirty = manifest.dirty_digest(git, wt)
        assert dirty == (tree["content"] if tree["dirty"] else False), (dirty, tree)
        return dirty

    assert agree() is False
    (wt / "notes.md").write_text("not code\n")
    assert agree() is False  # neither rule counts a note
    (wt / "_native.so").write_bytes(b"\x7fELF built")
    built = agree()
    assert built and isinstance(built, str)  # an ignored module that loads is dirty for both
    (wt / "_native.so").write_bytes(b"\x7fELF rebuilt")
    assert agree() != built


def test_the_measuring_environment_is_hashed_whole_so_an_unowned_module_changes_the_stamp(tmp_path: Path) -> None:
    """Codex's P1 on e67e4876f: dist_content_digest reads only the files a
    distribution's RECORD lists and their immediate directories, so an unowned
    sitecustomize.py, a module in a subdirectory no distribution lists, or a
    .pth loaded by the measuring interpreter changed nothing. site_tree_sha256
    hashes each site directory whole, measured in a real interpreter (a venv of
    its own holding one installed distribution). Control: the unchanged
    environment gives the same digest; each unowned file changes it."""
    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    site = manifest.site_dirs(python)[0]
    _dist(site, "measured", "1.0", {"measured/__init__.py": "X = 1\n"})

    def digest() -> str:
        script = "import sys; sys.path.insert(0, sys.argv[1]); import manifest; print(manifest.site_tree_sha256())"
        r = subprocess.run(
            [str(python), "-c", script, str(LAB)], capture_output=True, text=True, check=True, timeout=120
        )
        return r.stdout.strip().splitlines()[-1]

    first = digest()
    assert digest() == first  # control: the unchanged environment compares equal
    (site / "sitecustomize.py").write_text("print('ran at startup')\n", encoding="utf-8")
    second = digest()
    assert second != first  # an unowned module the interpreter imports at startup
    (site / "sitecustomize.py").unlink()
    assert digest() == first
    (site / "measured" / "plugins").mkdir()
    (site / "measured" / "plugins" / "bad.py").write_text("X = 2\n", encoding="utf-8")
    assert digest() != first  # a module under a subdirectory no distribution lists
    (site / "measured" / "plugins" / "bad.py").unlink()
    (site / "measured" / "plugins").rmdir()
    assert digest() == first
    (site / "extra.pth").write_text("import os\n", encoding="utf-8")
    assert digest() != first  # a .pth runs at every startup
