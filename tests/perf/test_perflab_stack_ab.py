"""perf-lab stacks and A/B: a stack installs and runs its own worktree's
dependencies, its teardown stops the whole process tree, the A/B statistics
resolve a delta only beyond twice its standard error, and the /proc window
counts helper churn honestly."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path

import psutil
import pytest

from tests.perf.perflab_support import LAB, REPO, _chromium, _load, _node, _node_json, pulse_server, set_default_sink

stack = _load("stack")
ab = _load("ab")


def test_stop_tree_stops_the_whole_tree_and_leaves_a_recycled_pid_alone() -> None:
    code = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"
    parent = subprocess.Popen([sys.executable, "-c", code])
    try:
        for _ in range(50):
            kids = psutil.Process(parent.pid).children(recursive=True)
            if kids:
                break
            time.sleep(0.1)
        assert kids, "grandchild never started"
        # a recorded creation time that does not match is someone else's process now
        assert stack.stop_tree([parent.pid], {str(parent.pid): 1.0}) == ([parent.pid], [])
        assert parent.poll() is None
        assert stack.stop_tree([parent.pid], {str(parent.pid): stack._create_time(parent.pid)}) == ([], [])
        assert parent.wait(timeout=10) is not None
        assert not any(k.is_running() and k.status() != psutil.STATUS_ZOMBIE for k in kids)
    finally:
        if parent.poll() is None:
            parent.kill()


def test_fixture_copy_holds_real_files_never_links(tmp_path: Path) -> None:
    src = tmp_path / "pack" / "data"
    src.mkdir(parents=True)
    (src / "state.db").write_bytes(b"rows")
    (tmp_path / "pack" / "outside.DAT").write_bytes(b"grid")
    with pytest.raises(FileNotFoundError):
        stack.materialize_fixture(tmp_path / "missing", tmp_path / "nowhere")
    plain = tmp_path / "plain"
    stack.materialize_fixture(src, plain)
    assert (plain / "state.db").read_bytes() == b"rows" and not (plain / "state.db").is_symlink()
    try:
        (src / "anlz.DAT").symlink_to(tmp_path / "pack" / "outside.DAT")
    except OSError as e:  # Windows without Developer Mode or SeCreateSymbolicLinkPrivilege
        pytest.skip(f"PLATFORM: creating a symlink needs symlink privilege here ({e}); the link case is untested")
    data = tmp_path / "copy"
    stack.materialize_fixture(src, data)
    assert (data / "anlz.DAT").read_bytes() == b"grid" and not (data / "anlz.DAT").is_symlink()
    (data / "anlz.DAT").write_bytes(b"engine wrote this")
    assert (tmp_path / "pack" / "outside.DAT").read_bytes() == b"grid"  # the canonical fixture is untouched


def test_up_runs_both_locked_installs_whatever_the_worktree_already_holds(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    fe = wt / "apps/webui/frontend"
    want = [(["pnpm", "install", "--frozen-lockfile"], fe), (["uv", "sync", "--locked", "--extra", "dev"], wt)]
    assert stack.locked_installs(wt) == want
    (fe / "node_modules/vite").mkdir(parents=True)
    (fe / "node_modules/vite/package.json").write_text("{}")
    py = stack.venv_python(wt)
    py.parent.mkdir(parents=True)
    py.write_text("")
    assert stack.locked_installs(wt) == want  # installed trees are no reason to skip
    assert stack.venv_python(wt, windows=True) == wt / ".venv/Scripts/python.exe"


def test_stack_env_runs_the_worktree_on_its_own_data_and_backend(tmp_path: Path) -> None:
    inherited = {
        "PATH": "/bin",
        "MUSIC_DJ_BACKEND_PORT": "1",
        "VITE_API_BASE": "http://elsewhere",
        "WEB_CONCURRENCY": "4",
    }
    env = stack.stack_env(tmp_path / "wt", tmp_path / "data", inherited)
    assert env["PATH"] == "/bin" and env["PYTHONPATH"] == str(tmp_path / "wt")
    assert env["MDT_DATA_DIR"] == str(tmp_path / "data") and env["MDT_LIBRARY_MODE"] == "local"
    assert env["VITE_API_BASE"] == "" and "MUSIC_DJ_BACKEND_PORT" not in env and "WEB_CONCURRENCY" not in env
    remote = stack.stack_env(tmp_path / "wt", tmp_path / "data", {"MDT_LIBRARY_MODE": " Remote "})
    # recorded as the app reads it, so the manifest's library_mode is the effective one
    assert remote["MDT_LIBRARY_MODE"] == "remote" and remote["MDT_CRATE_ROOT"] == str(tmp_path / "data")
    assert stack.stack_env(tmp_path / "wt", tmp_path / "data", {"MDT_LIBRARY_MODE": ""})["MDT_LIBRARY_MODE"] == "local"


def test_stack_env_pins_the_apps_behavior_switches_whatever_the_operator_exported(tmp_path: Path) -> None:
    """An operator's ODJ_/OPENDJ_/MDJ_ switch would change the workload without
    reaching the manifest; the app, reading the stack's env, sees online
    artwork off whatever was exported (control: the same app with the
    operator's env has it on)."""
    inherited = {
        "PATH": os.environ.get("PATH", ""),
        "ODJ_ARTWORK_ONLINE": "1",
        "OPENDJ_ENGINE_WARN_LOG": "/elsewhere.log",
        "MDJ_SKIP_TSAF_VALIDATION": "1",
    }
    env = stack.stack_env(REPO, tmp_path / "data", inherited)
    assert "OPENDJ_ENGINE_WARN_LOG" not in env and "MDJ_SKIP_TSAF_VALIDATION" not in env

    def online(e: dict[str, str]) -> str:
        argv = [sys.executable, "-c", "from apps.shared.artwork_sources import online_enabled as f; print(f())"]
        return subprocess.run(
            argv, env={**e, "PYTHONPATH": str(REPO)}, cwd=REPO, capture_output=True, text=True, check=True
        ).stdout.strip()

    assert online(env) == "False"
    assert online(inherited) == "True"  # control: the operator's switch is live when inherited


def test_stack_env_inherits_only_what_a_process_needs_to_start(tmp_path: Path) -> None:
    """Allocator and runtime settings change engine CPU and memory without
    reaching the manifest, so a stack inherits none of them: the operator's
    environment reaches it only by allowlist. The real interpreter, given the
    stack's env, runs without dev mode (its debug allocator hooks) though the
    operator exported it (control: the operator's env turns it on), and still
    starts with only PATH, HOME and temp space inherited."""
    inherited = {
        **os.environ,
        "PYTHONDEVMODE": "1",
        "PYTHONMALLOC": "malloc",
        "MALLOC_ARENA_MAX": "1",
        "GLIBC_TUNABLES": "glibc.malloc.arena_max=1",
        "NODE_OPTIONS": "--max-old-space-size=64",
        "UV_THREADPOOL_SIZE": "64",
        "SOME_UNKNOWN_KNOB": "1",
    }
    env = stack.stack_env(REPO, tmp_path / "data", inherited)
    kept = {k for k in env if k in inherited} - {"PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "TEMP", "TMP"}
    # what the stack sets itself, not what it inherited
    assert kept <= {"PYTHONPATH", "MDT_DATA_DIR", "MDT_LIBRARY_MODE", "VITE_API_BASE", "ODJ_ARTWORK_ONLINE"}, kept
    assert env["PATH"] == os.environ["PATH"]

    def dev_mode(e: dict[str, str]) -> str:
        argv = [sys.executable, "-c", "import sys; print(sys.flags.dev_mode)"]
        return subprocess.run(argv, env=e, cwd=REPO, capture_output=True, text=True, check=True).stdout.strip()

    assert dev_mode(env) == "False"
    assert dev_mode(inherited) == "True"  # control: the operator's setting is live when inherited


def test_an_unnamed_helper_under_a_browser_process_stays_in_the_browsers_cpu(tmp_path: Path) -> None:
    """The real sampler over a real process tree: a CPU-burning child no role
    rule names, under a process the rules call a renderer, is sampled as
    chrome-other, so analyze.py's chrome* CPU denominator keeps its CPU. The
    same child under a parent no rule names stays other (control)."""
    burn = "import time\nt = time.time()\nwhile time.time() - t < 30: pass"
    parent = f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', {burn!r}])\ntime.sleep(30)"
    roles: dict[str, list[str]] = {}
    for case, extra in (("browser", ["--type=renderer"]), ("plain", [])):
        root = subprocess.Popen([sys.executable, "-c", parent, *extra])
        try:
            deadline = time.time() + 10
            # until the child has exec'd: a fork still carries the parent's command line
            while time.time() < deadline and not any(
                "while" in " ".join(c.cmdline()) for c in psutil.Process(root.pid).children()
            ):
                time.sleep(0.05)
            out = tmp_path / case
            subprocess.run(
                [
                    sys.executable,
                    str(LAB / "sampler.py"),
                    "--out",
                    str(out),
                    "--root-pid",
                    str(root.pid),
                    "--duration",
                    "1",
                    "--interval",
                    "0.5",
                ],
                check=True,
                capture_output=True,
                timeout=60,
            )
        finally:
            for p in psutil.Process(root.pid).children(recursive=True):
                p.kill()
            root.kill()
            root.wait()
        meta = json.loads((out / "sampler.json").read_text(encoding="utf-8"))
        roles[case] = sorted(v["role"] for v in meta["roles"].values())
    assert roles["browser"] == ["chrome-other", "chrome-renderer"], roles
    assert roles["plain"] == ["other"], roles  # control: the root itself is left out, its child is other


# A driver stand-in run by real node from a file named driver.mjs: it writes
# its pid into OUT/driver.pid the way driver.mjs does, then starts a child the
# role rules call a renderer, as Chromium is the real driver's child.
_DRIVER_LIKE = """
import fs from 'node:fs';
import path from 'node:path';
import { spawn } from 'node:child_process';
const [out, py] = process.argv.slice(2);
fs.writeFileSync(path.join(out, 'driver.pid'), String(process.pid));
spawn(py, ['-c', 'import time; time.sleep(30)', '--type=renderer'], { stdio: 'ignore' });
setTimeout(() => process.exit(0), 30000);
"""

# A launcher shaped like `uv run --script sampler.py ...`: its own command line
# names sampler.py, and it starts the sampler's interpreter as a child after a
# delay (uv resolving the script's environment), so the driver started beside
# it can write driver.pid before the sampler process exists.
_LAUNCH = "import subprocess, sys, time; time.sleep(float(sys.argv[1])); sys.exit(subprocess.call(sys.argv[2:]))"


def _driver_like(tmp_path: Path, out: Path) -> subprocess.Popen:
    script = tmp_path / "bin" / "driver.mjs"
    script.parent.mkdir(exist_ok=True)
    script.write_text(_DRIVER_LIKE, encoding="utf-8")
    proc = subprocess.Popen([_node(), str(script), str(out), sys.executable])
    deadline = time.time() + 15
    while time.time() < deadline and _pid_in(out) != str(proc.pid):
        time.sleep(0.02)
    assert _pid_in(out) == str(proc.pid), "the driver stand-in never wrote its pid"
    return proc


def _pid_in(out: Path) -> str:
    try:
        return (out / "driver.pid").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _kill_tree(proc: subprocess.Popen) -> None:
    with contextlib.suppress(psutil.Error):
        for child in psutil.Process(proc.pid).children(recursive=True):
            child.kill()
    proc.kill()
    proc.wait()


def test_a_run_dir_holding_a_stale_driver_pid_is_refused_by_sampler_and_driver(tmp_path: Path) -> None:
    """A failed driver run leaves driver.pid behind. The sampler would take
    that old pid as a root and charge its surviving browser family to the
    retry, so the real sampler refuses a driver.pid that names a process that
    is not driver.mjs, a dead pid, or a real driver.mjs process started before
    the sampler was launched; the real driver refuses any driver.pid at all.
    Controls: the sampler takes a fresh dir, and the driver takes a dir holding
    only the sampler's own files (it writes its own pid there, then fails on
    the unreachable URL)."""
    old = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    older_dir = tmp_path / "older"
    older_dir.mkdir()
    older = _driver_like(tmp_path, older_dir)
    try:
        time.sleep(1.5)  # older than the sampler's launch by more than DRIVER_SLACK_S
        sampler = [sys.executable, str(LAB / "sampler.py"), "--duration", "0.5", "--interval", "0.25"]
        refusals = {}
        for case, pid in (("foreign", old.pid), ("dead", gone.pid), ("older", older.pid)):
            stale = tmp_path / case
            if case != "older":
                stale.mkdir()
                (stale / "driver.pid").write_text(str(pid), encoding="utf-8")
            r = subprocess.run(
                [*sampler, "--out", str(stale), "--driver-dir", str(stale)],
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
            assert r.returncode == 2 and "is not this run's driver" in r.stderr, (case, r.stderr)
            assert not (stale / "samples.jsonl").exists(), case
            refusals[case] = r.stderr
        assert "which is not driver.mjs" in refusals["foreign"], refusals
        assert "which is not running" in refusals["dead"], refusals
        assert "before this sampler was launched" in refusals["older"], refusals
        fresh = tmp_path / "fresh"
        r = subprocess.run(
            [*sampler, "--out", str(fresh), "--driver-dir", str(fresh)],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert r.returncode == 0, r.stderr  # control
        stale = tmp_path / "foreign"

        driver = [_node(), str(LAB / "driver.mjs"), "--url", "http://127.0.0.1:1/", "--ids", "a", "--commit", "x"]
        driver += ["--scenario", "leak", "--headless", "--chrome", _chromium()]
        r = subprocess.run([*driver, "--out", str(stale)], capture_output=True, text=True, check=False, timeout=120)
        assert r.returncode == 2 and "already holds a capture (driver.pid" in r.stderr, r.stderr
        assert (stale / "driver.pid").read_text(encoding="utf-8") == str(old.pid)
        # control: the sampler's files are not the driver's, so it proceeds past the check
        r = subprocess.run([*driver, "--out", str(fresh)], capture_output=True, text=True, check=False, timeout=120)
        assert "already holds" not in r.stderr, r.stderr
        assert (fresh / "driver.pid").read_text(encoding="utf-8").strip().isdigit()
    finally:
        old.kill()
        old.wait()
        _kill_tree(older)


def test_a_driver_that_writes_its_pid_before_the_sampler_looks_is_sampled(tmp_path: Path) -> None:
    """The documented flow backgrounds `uv run --script sampler.py` and starts
    the driver at once, so the driver can write driver.pid before the sampler
    process even exists. A real driver.mjs process does exactly that here,
    beside a launcher shaped like uv: the sampler accepts the pid and samples
    the driver's family (its renderer-like child). The ordering is asserted,
    not assumed: driver.pid exists while the launcher has no child yet, and
    the driver was created before the sampler's own process."""
    run = tmp_path / "run"
    run.mkdir()
    cmd = [sys.executable, "-c", _LAUNCH, "1.5", sys.executable, str(LAB / "sampler.py")]
    cmd += ["--out", str(run), "--driver-dir", str(run), "--duration", "1.5", "--interval", "0.25"]
    launcher = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    driver = _driver_like(tmp_path, run)
    try:
        assert psutil.Process(launcher.pid).children() == []  # the sampler has not started yet
        _, err = launcher.communicate(timeout=60)
        assert launcher.returncode == 0, err
        meta = json.loads((run / "sampler.json").read_text(encoding="utf-8"))
        assert meta["driver"] == {"pid": driver.pid, "refused": None}, meta["driver"]
        assert driver.pid in meta["roots"]
        assert psutil.Process(driver.pid).create_time() < meta["sampler_created_at"]  # the race really ran
        assert meta["launched_at"] < meta["sampler_created_at"]  # launch counted from the launcher
        assert sorted(v["role"] for v in meta["roles"].values()) == ["chrome-renderer"], meta["roles"]
    finally:
        _kill_tree(driver)
        if launcher.poll() is None:
            _kill_tree(launcher)


def test_a_driver_pid_written_during_the_run_is_validated_before_it_becomes_a_root(tmp_path: Path) -> None:
    """During the loop the sampler validates driver.pid the same way: a real
    driver.mjs started after the sampler is sampled (control, the normal flow),
    while a driver.pid that appears naming a driver.mjs older than the sampler
    never becomes a root, its family is not sampled, and the sampler exits 2
    saying the driver was never sampled."""
    older_dir = tmp_path / "older"
    older_dir.mkdir()
    older = _driver_like(tmp_path, older_dir)
    time.sleep(1.5)
    roles: dict[str, list[str]] = {}
    metas: dict[str, dict] = {}
    try:
        for case in ("live", "stale"):
            run = tmp_path / case
            cmd = [sys.executable, str(LAB / "sampler.py"), "--out", str(run), "--driver-dir", str(run)]
            sampler = subprocess.Popen(
                [*cmd, "--duration", "2.5", "--interval", "0.25"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            deadline = time.time() + 30
            while time.time() < deadline and not (run / "samples.jsonl").exists():
                time.sleep(0.02)
            assert (run / "samples.jsonl").exists(), sampler.stderr
            driver = _driver_like(tmp_path, run) if case == "live" else None
            if case == "stale":
                (run / "driver.pid").write_text(str(older.pid), encoding="utf-8")
            try:
                _, err = sampler.communicate(timeout=60)
            finally:
                if driver is not None:
                    _kill_tree(driver)
            metas[case] = {
                "rc": sampler.returncode,
                "err": err,
                **json.loads((run / "sampler.json").read_text("utf-8")),
            }
            roles[case] = sorted(v["role"] for v in metas[case]["roles"].values())
    finally:
        _kill_tree(older)
    assert metas["live"]["rc"] == 0 and roles["live"] == ["chrome-renderer"], metas["live"]  # control
    stale = metas["stale"]
    assert stale["rc"] == 2 and "the driver was never sampled" in stale["err"], stale
    assert older.pid not in stale["roots"] and roles["stale"] == [], stale
    assert "before this sampler was launched" in stale["driver"]["refused"], stale["driver"]


def test_a_stack_owns_its_listener_only_when_its_own_process_serves_the_port() -> None:
    """Real processes: a server's own pid (or its parent) owns its port; any
    other live pid does not, which is the old server a health probe would
    have answered from; an exited pid never does; a port nothing serves is
    not listening (control)."""
    parent = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import subprocess,sys; subprocess.run([sys.executable, '-m', 'http.server', '--bind', '127.0.0.1', '0'])",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline, port = time.monotonic() + 30, None
        while port is None and time.monotonic() < deadline:
            for child in psutil.Process(parent.pid).children(recursive=True):
                ports = [c.laddr.port for c in child.net_connections(kind="inet") if c.status == psutil.CONN_LISTEN]
                port = ports[0] if ports else None
            time.sleep(0.1)
        assert port is not None, "the server never listened"
        assert stack._listening(port)
        assert stack._owns_listener(parent.pid, port) is None  # a descendant of the launched pid serves it
        # a live server outside the first one's tree, listening on its own port:
        # a probe on `port` reaches the first server, so `other` must not own it
        other = subprocess.Popen(
            [sys.executable, "-m", "http.server", "--bind", "127.0.0.1", "0"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(300):
                if any(c.status == psutil.CONN_LISTEN for c in psutil.Process(other.pid).net_connections(kind="inet")):
                    break
                time.sleep(0.1)
            else:
                pytest.fail("the second server never listened")
            assert (
                stack._owns_listener(other.pid, port) == f"pid {other.pid} is not the process listening on port {port}"
            )
            # the check `up` and `show` both run, over a recorded stack state
            born = {str(p): stack._create_time(p) for p in (parent.pid, other.pid)}
            state = {"engine_pid": parent.pid, "vite_pid": parent.pid, "backend": port, "frontend": port}
            assert stack.ownership_faults({**state, "create_times": born}) == []
            assert stack.ownership_faults({**state, "vite_pid": other.pid, "create_times": born}) == [
                f"vite: pid {other.pid} is not the process listening on port {port}"
            ]
            # a pid that now names some other process (reuse) is refused whatever it listens on
            assert stack.ownership_faults({**state, "create_times": {str(parent.pid): 1.0}}) == [
                f"engine: pid {parent.pid} is not the process this stack launched",
                f"vite: pid {parent.pid} is not the process this stack launched",
            ]
        finally:
            other.kill()
            other.wait(timeout=15)
        assert stack._owns_listener(None, port) == "was not launched"
    finally:
        stack.stop_tree([parent.pid], {str(parent.pid): stack._create_time(parent.pid)})
        parent.wait(timeout=15)
    assert stack._owns_listener(parent.pid, port) == f"pid {parent.pid} exited"
    for _ in range(50):
        if not stack._listening(port):
            break
        time.sleep(0.1)
    assert not stack._listening(port)  # control: nothing serves it once the server is gone


def _git_repo(root: Path) -> Path:
    """A real git repository shaped like a checkout: apps/ code committed."""
    (root / "apps/webui/frontend").mkdir(parents=True)
    (root / "apps/engine.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "apps/webui/frontend/app.js").write_text("export const v = 1;\n", encoding="utf-8")
    (root / "apps/webui/frontend/pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
    (root / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (root / ".gitignore").write_text("apps/cache/\nnode_modules/\n.venv/\n", encoding="utf-8")
    git = [shutil.which("git") or "git", "-C", str(root)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    ident = ["-c", "user.name=perflab", "-c", "user.email=perflab@example.invalid"]
    subprocess.run([*git, *ident, "commit", "-q", "-m", "fixture"], check=True)
    return root


def _git_only_path(tmp_path: Path) -> str:
    """A PATH holding git and, checked, neither pnpm nor uv."""
    git_dir = str(Path(shutil.which("git") or "/usr/bin/git").parent)
    if shutil.which("pnpm", path=git_dir) or shutil.which("uv", path=git_dir):
        pytest.skip(f"UNAVAILABLE: {git_dir} holds git beside pnpm or uv, so no PATH lacks only the installers")
    return git_dir


def test_up_refuses_a_worktree_it_cannot_install_before_starting_anything(tmp_path: Path) -> None:
    """Real stack.py with no pnpm or uv on PATH: the missing install is named
    and nothing starts. A worktree that is not a checkout is refused too."""
    wt = _git_repo(tmp_path / "wt")
    data = tmp_path / "data"
    data.mkdir()
    scratch = tmp_path / "scratch"
    env = {**os.environ, "PERFLAB_SCRATCH": str(scratch), "PATH": _git_only_path(tmp_path)}

    def up(worktree: Path) -> subprocess.CompletedProcess[str]:
        argv = [sys.executable, str(LAB / "stack.py"), "up", "--name", "x", "--worktree", str(worktree)]
        return subprocess.run([*argv, "--data-src", str(data)], env=env, capture_output=True, text=True, check=False)

    r = up(wt)
    assert r.returncode == 2 and "pnpm is not on PATH" in r.stderr, r.stderr
    assert not (scratch / "stacks/x.json").exists() and not (scratch / "stacks/data-x").exists()
    r = up(tmp_path / "data")
    assert r.returncode == 2 and "is not a checkout" in r.stderr, r.stderr


# An installer on PATH named pnpm or uv that records each run (argv, cwd and
# the environment it got). It installs nothing: it observes what `up` passes
# to an installer, and is never evidence of what a real install does (the
# real pnpm and uv do that in the lockfile-change test below).
_INSTALLER = """
import json, os, sys
from pathlib import Path
row = {"tool": Path(sys.argv[0]).name, "argv": sys.argv[1:], "cwd": str(Path.cwd()), "env": dict(os.environ)}
# beside the installer itself: the environment carries nothing of the test
with open(Path(sys.argv[0]).parent / "installs.jsonl", "a", encoding="utf-8") as fh:
    fh.write(json.dumps(row) + "\\n")
"""


def _wheel(dist: Path, name: str) -> Path:
    """A minimal real wheel for `name` (one module), built by hand so the
    fixture needs no build backend and no index."""
    import zipfile

    mod, ver = name.replace("-", "_"), "0.1.0"
    whl = dist / f"{mod}-{ver}-py3-none-any.whl"
    info = f"{mod}-{ver}.dist-info"
    files = {
        f"{mod}.py": "VALUE = 1\n",
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {ver}\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: perflab\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = "".join(f"{k},,\n" for k in files) + f"{info}/RECORD,,\n"
    with zipfile.ZipFile(whl, "w") as z:
        for k, v in {**files, f"{info}/RECORD": record}.items():
            z.writestr(k, v)
    return whl


def _manifests(wt: Path, pkgs: Path, *names: str) -> None:
    """Point both manifests of wt at the local packages `names` alone (each a
    hand-made wheel and a plain package dir under pkgs): no index or registry."""
    fe = wt / "apps/webui/frontend"
    for name in names:
        if not (pkgs / name).is_dir():
            _wheel(pkgs, name)
            (pkgs / name).mkdir()
            (pkgs / name / "package.json").write_text(json.dumps({"name": name, "version": "0.1.0"}), encoding="utf-8")
    deps = ", ".join(f'"{n}"' for n in names)
    sources = "".join(
        f'{n} = {{ path = "{(pkgs / (n.replace("-", "_") + "-0.1.0-py3-none-any.whl")).as_posix()}" }}\n' for n in names
    )
    (wt / "pyproject.toml").write_text(
        '[project]\nname = "perflab-fixture"\nversion = "0.0.0"\nrequires-python = ">=3.10"\n'
        f"dependencies = [{deps}]\n\n[project.optional-dependencies]\ndev = []\n\n"
        f"[tool.uv]\npackage = false\n\n[tool.uv.sources]\n{sources}",
        encoding="utf-8",
    )
    js = {n: f"file:{(pkgs / n).as_posix()}" for n in names}
    (fe / "package.json").write_text(
        json.dumps({"name": "perflab-fixture", "version": "0.0.0", "private": True, "dependencies": js}),
        encoding="utf-8",
    )


def _lock(wt: Path, uv: str, pnpm: str, env: Mapping[str, str]) -> None:
    """Lock both manifests offline with the real tools."""
    fe = wt / "apps/webui/frontend"
    # each lock is written afresh from its manifest (the checkout's placeholder locks are not real ones)
    for argv, cwd, lock in (
        ([uv, "lock", "--offline"], wt, wt / "uv.lock"),
        ([pnpm, "install", "--lockfile-only", "--offline"], fe, fe / "pnpm-lock.yaml"),
    ):
        lock.unlink(missing_ok=True)
        r = subprocess.run(argv, cwd=cwd, env=dict(env), capture_output=True, text=True, check=False)
        assert r.returncode == 0 and lock.is_file(), (argv, r.stdout[-800:], r.stderr[-800:])


@pytest.mark.skipif(os.name == "nt", reason="the PATH holding only node, uv, pnpm and git is assembled from POSIX dirs")
def test_up_installs_over_existing_dependencies_so_a_lockfile_change_is_installed(tmp_path: Path) -> None:
    """Real pnpm and uv, through a real `stack.py up`, on a git checkout whose
    manifests depend only on local packages (locked offline, so no index or
    registry is reached). The tree is first installed with perflab-a; a new
    commit swaps both locks to perflab-b, and the next `up` installs b and
    prunes a, from both node_modules and .venv, although the stale trees were
    on disk. The overshoot control: an `up` with no lock change keeps a.
    `up` stops after the installs, at the vite the fixture does not ship."""
    uv, pnpm, node, git = (shutil.which(t) for t in ("uv", "pnpm", "node", "git"))
    if not (uv and pnpm and node and git):
        pytest.skip(f"UNAVAILABLE: real installers on PATH (uv={uv!r}, pnpm={pnpm!r}, node={node!r}, git={git!r})")
    wt = _git_repo(tmp_path / "wt")
    fe = wt / "apps/webui/frontend"
    data = tmp_path / "data"
    data.mkdir()
    pkgs = tmp_path / "pkgs"
    pkgs.mkdir()
    path = os.pathsep.join(dict.fromkeys(str(Path(t).parent) for t in (uv, pnpm, node, git)))
    clean = _operator_env(PATH=path)
    env = {**clean, "PERFLAB_SCRATCH": str(tmp_path / "scratch")}
    ident = ["-c", "user.name=perflab", "-c", "user.email=perflab@example.invalid"]

    def commit(msg: str) -> None:
        subprocess.run([git, "-C", str(wt), "add", "-A"], check=True)
        subprocess.run([git, "-C", str(wt), *ident, "commit", "-qm", msg], check=True)

    def up() -> subprocess.CompletedProcess[str]:
        argv = [sys.executable, str(LAB / "stack.py"), "up", "--name", "x", "--worktree", str(wt)]
        return subprocess.run([*argv, "--data-src", str(data)], env=env, capture_output=True, text=True, check=False)

    def installed() -> dict[str, set[str]]:
        site = list((wt / ".venv").glob("lib/python*/site-packages"))
        assert len(site) == 1, site  # the venv uv sync built, found (control for an empty set below)
        return {
            "node_modules": {p.name for p in fe.glob("node_modules/perflab-*")},
            "venv": {p.name for p in site[0].glob("perflab_*.py")},
        }

    def stopped_after_installs(r: subprocess.CompletedProcess[str]) -> None:
        assert r.returncode == 2 and "vite/package.json" in r.stderr and "is dirty" not in r.stderr, r.stderr

    _manifests(wt, pkgs, "perflab-a")
    _lock(wt, uv, pnpm, clean)
    commit("lock a")
    stopped_after_installs(up())
    assert installed() == {"node_modules": {"perflab-a"}, "venv": {"perflab_a.py"}}

    # overshoot control: no lock change, the installs keep a
    stopped_after_installs(up())
    assert installed() == {"node_modules": {"perflab-a"}, "venv": {"perflab_a.py"}}

    # a new revision locks b alone; a's install is still on disk
    _manifests(wt, pkgs, "perflab-b")
    _lock(wt, uv, pnpm, clean)
    commit("lock b")
    stopped_after_installs(up())
    assert installed() == {"node_modules": {"perflab-b"}, "venv": {"perflab_b.py"}}

    # frozen-lock semantics: both manifests now also ask for perflab-a, which
    # resolves, but neither lock was updated. Each real installer in turn
    # refuses (pnpm runs first; its manifest is then restored so uv is reached),
    # and nothing installed changes. An unfrozen install would add a and pass.
    locked_pkg_json = (fe / "package.json").read_text(encoding="utf-8")
    _manifests(wt, pkgs, "perflab-b", "perflab-a")
    commit("manifests ahead of their locks")
    for tool in ("pnpm", "uv"):
        r = up()
        assert r.returncode == 2 and "CalledProcessError" in r.stderr and f"/{tool}'" in r.stderr, r.stderr
        assert installed() == {"node_modules": {"perflab-b"}, "venv": {"perflab_b.py"}}
        (fe / "package.json").write_text(locked_pkg_json, encoding="utf-8")
        if tool == "pnpm":
            commit("pnpm manifest restored")


_OVERRIDES = {
    "UV_PYTHON": "/nonexistent",
    "UV_INDEX_URL": "http://invalid",
    "npm_config_registry": "http://invalid",
    "pnpm_config_registry": "http://invalid",
    "NPM_CONFIG_STORE_DIR": "/nonexistent",
    "PNPM_HOME": "/nonexistent",
    "PIP_INDEX_URL": "http://invalid",
    "NODE_OPTIONS": "--require=/nonexistent.js",
    "VIRTUAL_ENV": "/nonexistent",
}
_NETWORK = {"HTTPS_PROXY": "http://proxy.example.invalid:3128", "NODE_EXTRA_CA_CERTS": "/etc/ssl/perflab-ca.pem"}


def test_every_env_builder_is_an_allowlist_and_drops_installer_overrides() -> None:
    """The builders in envs.py, on one operator environment holding installer,
    runtime, git and port overrides: none passes them, each passes what its
    launch needs (controls)."""
    envs = _load("envs")
    inherited = {
        "PATH": "/bin",
        "HOME": "/Users/dev",
        "https_proxy": "http://lower.example.invalid:3128",
        "GIT_DIR": "/elsewhere/.git",
        "GIT_INDEX_FILE": "/elsewhere/index",
        "MUSIC_DJ_BACKEND_PORT": "1",
        "DISPLAY": ":9",
        "PLAYWRIGHT_BROWSERS_PATH": "/pw",
        "uv_python": "/nonexistent",  # names compare upper-cased, as Windows compares them
        **_OVERRIDES,
        **_NETWORK,
    }
    inst = envs.install_env(inherited)
    assert not [k for k in inst if k.upper().startswith(envs.INSTALL_DROPPED_PREFIXES)], inst
    assert not set(inst) & {*_OVERRIDES, "uv_python"}, inst
    for k in ("PATH", "HOME", "HTTPS_PROXY", "https_proxy", "NODE_EXTRA_CA_CERTS"):
        assert inst[k] == inherited[k], k  # control: programs, home and network reach the installers
    assert envs.git_env(inherited) == {"PATH": "/bin", "HOME": "/Users/dev"}  # no GIT_* redirection
    tool = envs.tool_env(inherited, PYTHONPATH="/wt")
    assert tool == {"PATH": "/bin", "HOME": "/Users/dev", "PYTHONPATH": "/wt"}  # no port override
    harness = envs.harness_env(inherited)
    assert harness["DISPLAY"] == ":9" and harness["PLAYWRIGHT_BROWSERS_PATH"] == "/pw" and "NODE_OPTIONS" not in harness
    with pytest.raises(ValueError, match="passes dropped variables"):
        envs._allow(inherited, frozenset({"PATH", "UV_PYTHON"}))  # a widened allowlist is refused


@pytest.mark.skipif(os.name == "nt", reason="the recording installers are shebang scripts, which Windows does not run")
def test_up_runs_the_installers_without_the_operators_overrides(tmp_path: Path) -> None:
    """A real `stack.py up` launched with UV_PYTHON, npm_config_*, PNPM_*,
    PIP_*, NODE_OPTIONS and VIRTUAL_ENV in its environment: the installers it
    runs (recording ones on PATH, which log the environment they got) see none
    of them, while PATH and the proxy and CA variables reach them (control)."""
    wt = _git_repo(tmp_path / "wt")
    data = tmp_path / "data"
    data.mkdir()
    bin_dir = tmp_path / "installers"
    bin_dir.mkdir()
    for name in ("pnpm", "uv"):
        tool = bin_dir / name
        tool.write_text(f"#!{sys.executable}\n{_INSTALLER}", encoding="utf-8")
        tool.chmod(0o755)
    record = bin_dir / "installs.jsonl"
    path = os.pathsep.join([str(bin_dir), _git_only_path(tmp_path)])
    env = {"PATH": path, "HOME": str(Path.home()), "PERFLAB_SCRATCH": str(tmp_path / "scratch")}
    env |= {**_OVERRIDES, **_NETWORK}
    argv = [sys.executable, str(LAB / "stack.py"), "up", "--name", "x", "--worktree", str(wt), "--data-src", str(data)]
    r = subprocess.run(argv, env=env, capture_output=True, text=True, check=False)
    rows = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()] if record.exists() else []
    assert [x["tool"] for x in rows] == ["pnpm", "uv"], (rows, r.stderr)
    for row in rows:
        seen = row["env"]
        assert not set(seen) & set(_OVERRIDES), (row["tool"], sorted(set(seen) & set(_OVERRIDES)))
        assert seen["PATH"] == path and {k: seen.get(k) for k in _NETWORK} == _NETWORK, row["tool"]  # control


# Runs one stack.py function in a real child interpreter, under the
# environment the test hands it, and prints its result as JSON: the test
# process's own environment is never changed.
_STACK_CALL = """
import importlib.util, json, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("perflab_stack", sys.argv[1])
stack = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stack)
fn, args = sys.argv[2], [Path(a) for a in sys.argv[3:]]
print(json.dumps(getattr(stack, fn)(*args)))
"""


def _operator_env(**overrides: str) -> dict[str, str]:
    """A copy of this process's environment with no git redirection and no
    installer settings of its own, plus the overrides an operator exported."""
    base = {k: v for k, v in os.environ.items() if not k.upper().startswith(("GIT_", "UV_", "VIRTUAL_ENV"))}
    return {**base, **overrides}


def _stack_call(env: Mapping[str, str], fn: str, *args: Path) -> subprocess.CompletedProcess[str]:
    argv = [sys.executable, "-c", _STACK_CALL, str(LAB / "stack.py"), fn, *map(str, args)]
    return subprocess.run(argv, env=dict(env), capture_output=True, text=True, check=False, timeout=600)


def test_the_real_locked_installers_ignore_the_operators_overrides(tmp_path: Path) -> None:
    """Real uv and pnpm, through stack.install_deps in a child process whose
    environment holds UV_PYTHON=/nonexistent and the registry
    http://invalid (as npm_config_registry, which pnpm before 11 reads, and
    pnpm_config_registry, which pnpm 11, the frontend's packageManager, reads
    instead), on a dependency-free project locked offline: both installs
    succeed, because neither installer sees them. Control: under that same
    environment, plain uv fails on the interpreter and plain pnpm reports the
    invalid registry, so the overrides are live."""
    uv, pnpm = shutil.which("uv"), shutil.which("pnpm")
    if not (uv and pnpm):
        pytest.skip(f"UNAVAILABLE: real installers on PATH (uv={uv!r}, pnpm={pnpm!r})")
    wt = tmp_path / "wt"
    fe = wt / "apps/webui/frontend"
    fe.mkdir(parents=True)
    (wt / "pyproject.toml").write_text(
        '[project]\nname = "perflab-fixture"\nversion = "0.0.0"\nrequires-python = ">=3.10"\n'
        "dependencies = []\n\n[project.optional-dependencies]\ndev = []\n\n[tool.uv]\npackage = false\n",
        encoding="utf-8",
    )
    (fe / "package.json").write_text(
        '{"name": "perflab-fixture", "version": "0.0.0", "private": true}', encoding="utf-8"
    )
    clean = _operator_env()
    subprocess.run([uv, "lock", "--offline"], cwd=wt, env=clean, check=True, capture_output=True)
    subprocess.run(
        [pnpm, "install", "--lockfile-only", "--offline"], cwd=fe, env=clean, check=True, capture_output=True
    )
    env = _operator_env(
        UV_PYTHON="/nonexistent", npm_config_registry="http://invalid", pnpm_config_registry="http://invalid"
    )
    plain_uv = subprocess.run(
        [uv, "sync", "--locked", "--extra", "dev"], cwd=wt, env=env, capture_output=True, text=True, check=False
    )
    assert plain_uv.returncode != 0 and "No interpreter found" in plain_uv.stderr, plain_uv.stderr  # control
    plain_pnpm = subprocess.run(
        [sys.executable, "-c", "import os; print(os.environ.get('npm_config_registry', ''))"],
        cwd=fe,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert plain_pnpm.stdout.strip() == "http://invalid", plain_pnpm  # control: override is live in the child env
    log = tmp_path / "install.log"
    r = _stack_call(env, "install_deps", wt, log)
    assert r.returncode == 0, f"{r.stderr[-1500:]}\n{log.read_text(encoding='utf-8') if log.exists() else ''}"
    assert stack.venv_python(wt).is_file() and (fe / "node_modules").is_dir()
    assert "No interpreter found" not in log.read_text(encoding="utf-8")


def test_git_reads_of_a_worktree_ignore_git_redirection_in_the_environment(tmp_path: Path) -> None:
    """stack.tree_identity in a child process whose environment points GIT_DIR
    and GIT_WORK_TREE at another, dirty repository: the identity is still this
    worktree's clean HEAD (git_env drops them). Control: a plain git call under
    that same environment really reads the other repository."""
    wt = _git_repo(tmp_path / "wt")
    sha = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    other = _git_repo(tmp_path / "other")
    (other / "apps/engine.py").write_text("VALUE = 7\n", encoding="utf-8")  # the other tree is dirty
    env = _operator_env(GIT_DIR=str(other / ".git"), GIT_WORK_TREE=str(other))
    plain = subprocess.run(
        ["git", "-C", str(wt), "status", "--porcelain"], env=env, capture_output=True, text=True, check=False
    )
    assert "apps/engine.py" in plain.stdout, plain  # control: the redirection is live
    r = _stack_call(env, "tree_identity", wt)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"revision": sha.stdout.strip(), "head": sha.stdout.strip(), "dirty": False}


def test_up_runs_only_a_clean_tree_and_verify_catches_a_change_made_mid_run(tmp_path: Path) -> None:
    """A real git repository. up refuses a tree with a tracked change or an
    untracked file under apps/ (the code a stack runs) before anything starts;
    a clean tree, and an untracked or gitignored file outside that code, pass
    the gate (the run then stops at the missing installer, past it). With
    --allow-dirty the head is <sha>+dirty.<hash>, never the bare SHA, and
    ledger.py refuses it as a commit. The identity re-derived after a run
    catches a file modified mid-run, a new commit, and a dirty file edited
    again; an untouched tree reads unchanged (control)."""
    wt = _git_repo(tmp_path / "wt")
    data = tmp_path / "data"
    data.mkdir()
    env = {**os.environ, "PERFLAB_SCRATCH": str(tmp_path / "scratch"), "PATH": _git_only_path(tmp_path)}
    sha = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    sha = sha.stdout.strip()

    def up(*extra: str) -> subprocess.CompletedProcess[str]:
        argv = [sys.executable, str(LAB / "stack.py"), "up", "--name", "x", "--worktree", str(wt)]
        argv += ["--data-src", str(data), *extra]
        return subprocess.run(argv, env=env, capture_output=True, text=True, check=False)

    clean = up()
    assert clean.returncode == 2 and "pnpm is not on PATH" in clean.stderr, clean.stderr  # control: past the gate
    clean_id = stack.tree_identity(wt)
    assert clean_id == {"revision": sha, "head": sha, "dirty": False}
    (wt / "notes.txt").write_text("outside the code\n", encoding="utf-8")
    (wt / "apps/cache").mkdir()
    (wt / "apps/cache/blob.bin").write_bytes(b"ignored")
    assert stack.tree_identity(wt) == clean_id  # untracked outside apps/, and ignored files, do not count
    assert "is dirty" not in up().stderr

    (wt / "apps/engine.py").write_text("VALUE = 2\n", encoding="utf-8")
    (tmp_path / "scratch/stacks/x-install.log").unlink()  # the clean runs reached the installer
    r = up()
    assert r.returncode == 2 and "is dirty" in r.stderr and "apps/engine.py" in r.stderr, r.stderr
    assert not (tmp_path / "scratch/stacks/x-install.log").exists()  # refused before installing anything
    dirty = up("--allow-dirty")
    assert "is dirty" not in dirty.stderr and "pnpm is not on PATH" in dirty.stderr, dirty.stderr
    ident = stack.tree_identity(wt)
    assert ident["revision"].startswith(f"{sha}+dirty.") and ident["revision"] != sha, ident
    ledger = _load("ledger")
    assert ledger._capture_revision(None, ident["revision"])[0] == ident["revision"]  # recorded as given
    assert ledger._capture_revision(ident["revision"], None)[0] is None  # never accepted as a commit id
    subprocess.run(["git", "-C", str(wt), "checkout", "--", "apps/engine.py"], check=True)
    (wt / "apps/new_module.py").write_text("X = 1\n", encoding="utf-8")
    r = up()
    assert r.returncode == 2 and "?? apps/new_module.py" in r.stderr, r.stderr
    (wt / "apps/new_module.py").unlink()

    # mid-run: the identity recorded at up, re-derived after the "measurement"
    state = {"worktree": str(wt), "tree": stack.tree_identity(wt)}
    assert stack.tree_drift(state) is None  # control: nothing changed
    stack._require_unchanged(wt, state["tree"])  # control: what up checks after installing
    (wt / "apps/engine.py").write_text("VALUE = 9\n", encoding="utf-8")
    with pytest.raises(ValueError, match="changed while its dependencies were installed"):
        stack._require_unchanged(wt, state["tree"])
    subprocess.run(["git", "-C", str(wt), "checkout", "--", "apps/engine.py"], check=True)
    (wt / "apps/webui/frontend/app.js").write_text("export const v = 2;\n", encoding="utf-8")
    assert "apps/webui/frontend/app.js" in (stack.tree_drift(state) or ""), stack.tree_drift(state)
    subprocess.run(["git", "-C", str(wt), "checkout", "--", "apps/webui/frontend/app.js"], check=True)
    assert stack.tree_drift(state) is None
    (wt / "apps/engine.py").write_text("VALUE = 3\n", encoding="utf-8")
    ident = ["-c", "user.name=perflab", "-c", "user.email=perflab@example.invalid"]
    subprocess.run(["git", "-C", str(wt), *ident, "commit", "-qam", "moved"], check=True)
    assert "HEAD moved" in (stack.tree_drift(state) or ""), stack.tree_drift(state)
    # an --allow-dirty stack: the same dirty path edited again is a change too
    (wt / "apps/engine.py").write_text("VALUE = 4\n", encoding="utf-8")
    state = {"worktree": str(wt), "tree": stack.tree_identity(wt)}
    (wt / "apps/engine.py").write_text("VALUE = 5\n", encoding="utf-8")
    assert "same paths, different contents" in (stack.tree_drift(state) or ""), stack.tree_drift(state)


def test_an_untracked_file_where_a_stack_resolves_code_makes_the_tree_dirty(tmp_path: Path) -> None:
    """The engine runs with the worktree root on PYTHONPATH, so an untracked
    root-level sitecustomize.py runs in it: real stack.py up refuses the tree,
    and the identity re-derived after a run (what verify reads) reports it.
    Controls: an untracked document at the root, or under a code directory,
    does not count, while any untracked file under vite's root does (vite
    serves public/ as is)."""
    wt = _git_repo(tmp_path / "wt")
    data = tmp_path / "data"
    data.mkdir()
    env = {**os.environ, "PERFLAB_SCRATCH": str(tmp_path / "scratch"), "PATH": _git_only_path(tmp_path)}
    argv = [sys.executable, str(LAB / "stack.py"), "up", "--name", "x", "--worktree", str(wt), "--data-src", str(data)]
    state = {"worktree": str(wt), "tree": stack.tree_identity(wt)}
    (wt / "notes.txt").write_text("a note\n", encoding="utf-8")
    (wt / "apps/README.md").write_text("# apps\n", encoding="utf-8")
    assert stack.tree_drift(state) is None and not stack.tree_identity(wt)["dirty"]  # control: documents
    (wt / "sitecustomize.py").write_text("import os\n", encoding="utf-8")
    r = subprocess.run(argv, env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 2 and "is dirty" in r.stderr and "?? sitecustomize.py" in r.stderr, r.stderr
    assert "sitecustomize.py" in (stack.tree_drift(state) or ""), stack.tree_drift(state)
    (wt / "sitecustomize.py").unlink()
    (wt / "apps/webui/frontend/public").mkdir()
    (wt / "apps/webui/frontend/public/robots.txt").write_text("User-agent: *\n", encoding="utf-8")
    assert stack.tree_identity(wt)["untracked"] == ["apps/webui/frontend/public/robots.txt"]


def test_every_pythonpath_entry_stack_env_sets_is_scanned_for_untracked_code(tmp_path: Path) -> None:
    """For each PYTHONPATH entry stack_env sets, and the engine's working
    directory, an untracked module placed there makes the tree dirty. Fails the
    day stack_env gains an entry the identity does not scan."""
    wt = _git_repo(tmp_path / "wt")
    entries = [Path(p) for p in stack.stack_env(wt, tmp_path / "data", {})["PYTHONPATH"].split(os.pathsep) if p]
    assert entries, "stack_env sets no PYTHONPATH"
    for entry in [*entries, stack.engine_cwd(wt)]:
        planted = entry / "perflab_shadow.py"
        planted.write_text("X = 1\n", encoding="utf-8")
        try:
            rel = planted.relative_to(wt).as_posix()
            assert rel in stack.tree_identity(wt).get("untracked", []), (entry, stack.tree_identity(wt))
        finally:
            planted.unlink()
    assert not stack.tree_identity(wt)["dirty"]  # control: nothing planted


_IGNORE_LIKE_THE_REPO = (
    "__pycache__/\n*.pyc\n*.so\n.env\n.env.*\ntarget/\napps/webui/frontend/gen/\napps/webui/frontend/build/\n"
)


def _ignore_like_the_repo(wt: Path) -> None:
    """Commit the repo's own kinds of ignore rule into a _git_repo fixture."""
    gi = wt / ".gitignore"
    gi.write_text(gi.read_text(encoding="utf-8") + _IGNORE_LIKE_THE_REPO, encoding="utf-8")
    git = [shutil.which("git") or "git", "-C", str(wt)]
    ident = ["-c", "user.name=perflab", "-c", "user.email=perflab@example.invalid"]
    subprocess.run([*git, *ident, "commit", "-q", "-am", "ignore rules"], check=True)


def test_an_ignored_file_a_stack_can_load_makes_the_tree_dirty(tmp_path: Path) -> None:
    """A gitignored root sitecustomize.pyc, compiled from a module that sets a
    marker, really runs in a Python started with the worktree on PYTHONPATH
    (as the engine is), so real stack.py up refuses the tree and the identity
    re-derived after a run (what verify reads) names it. Each other loadable
    kind counts too. Controls: a clean tree, a validated __pycache__ pyc of a
    tracked module, and ignored files no process loads stay clean."""
    import importlib.util
    import py_compile

    wt = _git_repo(tmp_path / "wt")
    _ignore_like_the_repo(wt)
    data = tmp_path / "data"
    data.mkdir()
    env = {**os.environ, "PERFLAB_SCRATCH": str(tmp_path / "scratch"), "PATH": _git_only_path(tmp_path)}
    argv = [sys.executable, str(LAB / "stack.py"), "up", "--name", "x", "--worktree", str(wt), "--data-src", str(data)]
    state = {"worktree": str(wt), "tree": stack.tree_identity(wt)}
    assert not state["tree"]["dirty"]  # control: a clean tree

    def untracked() -> list[str]:
        return stack.tree_identity(wt).get("untracked", [])

    # controls: what Python validates against a tracked source, or never imports
    for mode in (py_compile.PycInvalidationMode.TIMESTAMP, py_compile.PycInvalidationMode.CHECKED_HASH):
        py_compile.compile(str(wt / "apps/engine.py"), doraise=True, invalidation_mode=mode)
        assert untracked() == [] and stack.tree_drift(state) is None, (mode, untracked())
    (wt / ".venv/lib").mkdir(parents=True)
    (wt / ".venv/lib/shadow.py").write_text("X = 1\n", encoding="utf-8")
    (wt / "target").mkdir()
    (wt / "target/CACHEDIR.TAG").write_text("Signature: 8a477f597d28d172789f06886806bc55\n", encoding="utf-8")
    (wt / "target/debug").mkdir()
    (wt / "target/debug/lib_native.so").write_bytes(b"\x7fELF")
    (wt / "apps/webui/frontend/build").mkdir()
    (wt / "apps/webui/frontend/build/app.js").write_text("export const v = 2;\n", encoding="utf-8")
    (wt / "apps/webui/frontend/node_modules/x").mkdir(parents=True)
    (wt / "apps/webui/frontend/node_modules/x/index.js").write_text("export {};\n", encoding="utf-8")
    (wt / ".env").write_text("# ports\nMUSIC_DJ_BACKEND_PORT=1\nMUSIC_DJ_FRONTEND_PORT=2\n", encoding="utf-8")
    assert untracked() == [] and stack.tree_drift(state) is None, untracked()

    # the reported case: a sourceless root sitecustomize.pyc runs on startup
    src = tmp_path / "src/sitecustomize.py"
    src.parent.mkdir()
    src.write_text("import builtins\nbuiltins.PERFLAB_MARKER = 'planted'\n", encoding="utf-8")
    py_compile.compile(str(src), cfile=str(wt / "sitecustomize.pyc"), doraise=True)
    probe = subprocess.run(
        [sys.executable, "-c", "import builtins; print(getattr(builtins, 'PERFLAB_MARKER', None))"],
        env={**stack.base_env(os.environ), "PYTHONPATH": str(wt)},
        capture_output=True,
        text=True,
        check=True,
    )
    assert probe.stdout.strip() == "planted", probe  # it really runs, ignored or not
    assert (
        subprocess.run(
            [shutil.which("git") or "git", "-C", str(wt), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        == ""
    )  # and git status calls the tree clean
    r = subprocess.run(argv, env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 2 and "is dirty" in r.stderr and "sitecustomize.pyc" in r.stderr, r.stderr
    assert "sitecustomize.pyc" in (stack.tree_drift(state) or ""), stack.tree_drift(state)
    (wt / "sitecustomize.pyc").unlink()
    assert stack.tree_drift(state) is None

    # every other loadable kind, one at a time
    py_compile.compile(
        str(wt / "apps/engine.py"), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH
    )
    unchecked = Path(importlib.util.cache_from_source(str(wt / "apps/engine.py"))).relative_to(wt).as_posix()
    assert untracked() == [unchecked], untracked()  # loaded without looking at its source
    shutil.rmtree(wt / "apps/__pycache__")
    for rel, body in [
        ("_native.abi3.so", b"\x7fELF"),
        ("usercustomize.pyc", b"\0" * 16),
        ("apps/cache/helper.py", b"X = 1\n"),
        ("apps/webui/frontend/gen/route.js", b"export {};\n"),
        ("apps/webui/frontend/.env.local", b"VITE_X=1\n"),
        (".env.development.local", b"MUSIC_DJ_X=1\n"),
    ]:
        (wt / rel).parent.mkdir(parents=True, exist_ok=True)
        (wt / rel).write_bytes(body)
        try:
            assert untracked() == [rel], (rel, untracked())
            assert rel in (stack.tree_drift(state) or ""), (rel, stack.tree_drift(state))
        finally:
            (wt / rel).unlink()
    # the root .env counts once it holds a setting besides the ports up writes,
    # and its identity does not move when only the ports do
    (wt / ".env").write_text("MUSIC_DJ_BACKEND_PORT=1\nMDT_LIBRARY_MODE=remote\n", encoding="utf-8")
    first = stack.tree_identity(wt)
    assert first["untracked"] == [".env"], first
    (wt / ".env").write_text("MUSIC_DJ_BACKEND_PORT=7\nMDT_LIBRARY_MODE=remote\n", encoding="utf-8")
    assert stack.tree_identity(wt) == first
    (wt / ".env").write_text("MUSIC_DJ_BACKEND_PORT=7\nMDT_LIBRARY_MODE=local\n", encoding="utf-8")
    assert stack.tree_identity(wt)["content"] != first["content"]


def test_stack_processes_start_detached_through_one_platform_seam() -> None:
    """Both arms of the seam, by explicit platform: a new process group on
    Windows, a new session elsewhere. The arm for this platform then starts a
    real process outside the caller's group, so the terminal's Ctrl-C reaches
    `up` (which tears down) and never the servers directly."""
    assert stack.detached_kwargs("win32") == {"creationflags": 0x200}
    assert stack.detached_kwargs("linux") == {"start_new_session": True}
    assert stack.detached_kwargs("darwin") == {"start_new_session": True}
    if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        assert subprocess.CREATE_NEW_PROCESS_GROUP == 0x200
    if not hasattr(os, "getsid"):
        return  # session ids are POSIX; the Windows arm is checked by value above
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], **stack.detached_kwargs())
    plain = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert os.getsid(child.pid) == child.pid != os.getsid(0)
        assert os.getpgid(child.pid) != os.getpgid(0)
        assert os.getsid(plain.pid) == os.getsid(0)  # control: without the seam it shares the caller's session
    finally:
        for proc in (child, plain):
            proc.kill()
            proc.wait()


@pytest.mark.skipif(os.environ.get("PERFLAB_STACK_E2E") != "1", reason="UNAVAILABLE: set PERFLAB_STACK_E2E=1")
def test_a_real_stack_comes_up_on_its_own_installs_and_down_leaves_nothing(tmp_path: Path) -> None:
    """A fresh worktree of this HEAD with no node_modules or .venv: up installs
    both from that worktree's lockfiles, serves /performance, and down stops
    every process it started. Opt-in: it installs real dependencies."""
    sha = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    wt = tmp_path / "wt"
    subprocess.run(["git", "-C", str(REPO), "worktree", "add", "--detach", str(wt), sha.stdout.strip()], check=True)
    env = {**os.environ, "PERFLAB_SCRATCH": str(tmp_path / "scratch")}
    run = lambda *a: subprocess.run(  # noqa: E731
        [sys.executable, str(LAB / "stack.py"), *a], env=env, capture_output=True, text=True, check=False, timeout=900
    )
    try:
        data = tmp_path / "data"
        data.mkdir()
        assert not stack.venv_python(wt).exists(), "a fresh worktree must start without dependencies"
        assert not (wt / "apps/webui/frontend/node_modules").exists()
        r = run("up", "--name", "e2e", "--worktree", str(wt), "--data-src", str(data))
        assert r.returncode == 0, r.stderr
        m = json.loads(r.stdout.strip().splitlines()[-1])["manifest"]
        assert _load("manifest").problem(m) is None and m["dirty"] is False and m["commit"] == sha.stdout.strip()
        assert stack.venv_python(wt).is_file() and (wt / "apps/webui/frontend/node_modules/vite").is_dir()
        assert (wt / "apps/webui/frontend/node_modules").is_dir() and not (
            wt / "apps/webui/frontend/node_modules"
        ).is_symlink()
        assert run("show", "--name", "e2e").returncode == 0
        assert run("verify", "--name", "e2e").returncode == 0  # control: nothing changed since up
        # a tracked file modified while the stack runs: its head no longer names what serves
        target = wt / "apps/webui/frontend/package.json"
        original = target.read_bytes()
        target.write_bytes(original + b"\n")
        r = run("verify", "--name", "e2e")
        assert r.returncode == 3 and "apps/webui/frontend/package.json" in r.stderr, r.stderr
        assert run("show", "--name", "e2e").returncode == 3
        target.write_bytes(original)
        assert run("verify", "--name", "e2e").returncode == 0
        # an untracked sitecustomize.py at the root runs in every Python the stack starts
        planted = wt / "sitecustomize.py"
        planted.write_text("import os\n", encoding="utf-8")
        r = run("verify", "--name", "e2e")
        assert r.returncode == 3 and "sitecustomize.py" in r.stderr, r.stderr
        planted.unlink()
        assert run("verify", "--name", "e2e").returncode == 0  # control: an untouched stack verifies
        # the same module compiled and gitignored (*.pyc): Python still runs it sourceless
        import py_compile

        source = tmp_path / "sitecustomize.py"
        source.write_text("import os\n", encoding="utf-8")
        py_compile.compile(str(source), cfile=str(wt / "sitecustomize.pyc"), doraise=True)
        r = run("verify", "--name", "e2e")
        assert r.returncode == 3 and "sitecustomize.pyc" in r.stderr, r.stderr
        (wt / "sitecustomize.pyc").unlink()
        assert run("verify", "--name", "e2e").returncode == 0
        # vite dies and a different server binds its port: a later capture would
        # load that server's pages, so verify must refuse the stack
        state = json.loads((tmp_path / "scratch/stacks/e2e.json").read_text(encoding="utf-8"))
        assert stack.stop_tree([state["vite_pid"]], state["create_times"]) == ([], [])
        squatter = subprocess.Popen(
            [sys.executable, "-m", "http.server", "--bind", "127.0.0.1", str(state["frontend"])],
            cwd=tmp_path,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 15
            while not stack._listening(state["frontend"]) and time.monotonic() < deadline:
                time.sleep(0.1)
            assert stack._owns_listener(squatter.pid, state["frontend"]) is None, "the replacement never bound"
            r = run("verify", "--name", "e2e")
            assert r.returncode == 3 and "vite:" in r.stderr, r.stderr
            assert "engine:" not in r.stderr, r.stderr  # the engine still serves its own port
        finally:
            squatter.kill()
            squatter.wait()
        assert run("down", "--name", "e2e").returncode == 0
        time.sleep(2)
        left = []
        for proc in psutil.process_iter():
            try:
                if Path(proc.cwd()).resolve().is_relative_to(wt.resolve()):
                    left.append(proc)
            except (psutil.Error, OSError):
                continue
        for proc in left:
            proc.kill()
        assert not left, [p.pid for p in left]
        assert run("show", "--name", "e2e").returncode == 2  # gone, not stale
    finally:
        # a failed assertion above must not leak the stack's servers into later tests
        if (tmp_path / "scratch/stacks/e2e.json").exists():
            run("down", "--name", "e2e")
        subprocess.run(["git", "-C", str(REPO), "worktree", "remove", "--force", str(wt)], check=False)


_LAUNCH_IDENTITY = """
import path from 'node:path';
import { createRequire } from 'node:module';
const [lab, chrome, ...args] = process.argv.slice(1);
const { launchIdentity } = await import(path.join(lab, 'capture-meta.mjs'));
const { chromium } = createRequire(path.join(lab, '../../../apps/webui/frontend/package.json'))('playwright');
const browser = await chromium.launch({ headless: true, executablePath: chrome, args: ['--autoplay-policy=no-user-gesture-required', ...args] });
try { console.log(JSON.stringify(await launchIdentity(browser))); } finally { await browser.close(); }
"""

_CHANGES = """
const { identityChanges } = await import(process.argv[1]);
const pairs = JSON.parse(process.argv[2]);
console.log(JSON.stringify(pairs.map(([a, b]) => identityChanges(a, b))));
"""


def test_every_ab_launch_is_checked_against_one_graphics_and_audio_identity() -> None:
    """Real Chromium launches as abwin makes them, on a real PulseAudio server:
    two plain launches have one identity (control); a launch whose GL backend
    changed is named only by graphics fields; a launch after the OS default
    switched to another sink of the same format is named only by
    audio_output.device; an identity with no audio output is named whole.
    abwin stamps every launch, warm-ups and every rep of both sides, before
    any page exists, faults a launch whose output device is unknown (fail
    closed), and ab.py makes any fault UNKNOWN."""
    chrome = _chromium()
    with pulse_server() as env:

        def launch(*args: str) -> dict:
            return _node_json(_LAUNCH_IDENTITY, str(LAB), chrome, *args, env=env, timeout=120)

        ref, same, nogl = launch(), launch(), launch("--use-gl=disabled")
        set_default_sink(env, "perflab_b")
        moved = launch()
    pairs = [[ref, same], [ref, nogl], [ref, moved], [ref, {"graphics": ref["graphics"]}]]
    changes = subprocess.run(
        [_node(), "--input-type=module", "-e", _CHANGES, (LAB / "capture-meta.mjs").as_uri(), json.dumps(pairs)],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    same_c, gl_c, sink_c, missing_c = json.loads(changes.stdout)
    assert ref["graphics"]["gl_renderer"] and ref["audio_output"]["device"].startswith("pulse:perflab_a "), ref
    assert same_c == []
    assert gl_c and all(k.startswith("graphics.") for k in gl_c) and "graphics.gl_renderer" in gl_c, gl_c
    assert sink_c == ["audio_output.device"], sink_c
    assert missing_c == ["audio_output"]
    src = (LAB / "abwin.mjs").read_text(encoding="utf-8")
    side = src[src.index("async function runSide(") :]
    assert side.index("const identity = await stampLaunch(browser, side, rep);") < side.index(
        "const ctx = await browser.newContext("
    )
    assert "result.browsers.push({ side, rep, version: r.build ?? null, identity: r.identity });" in src
    warm = src[src.index("// Warm-up:") :]
    assert "const warmIdentity = await stampLaunch(browser, side, 'warm-up');" in warm
    assert "result.browsers.push({ side, rep: 'warm-up', version: browser.version(), identity: warmIdentity });" in warm
    assert warm.index("stampLaunch(browser, side, 'warm-up')") < warm.index("await browser.newPage()")
    stamp = src[src.index("async function stampLaunch(") :]
    stamp = stamp[: stamp.index("\n}\n")]
    assert "const changed = identityChanges(result.identity, identity);" in stamp
    assert (
        "if (changed.length) result.identity_faults.push(`${side} ${rep}: differs from ${result.identity.launch} in"
        in stamp
    )
    assert "if (!result.identity) result.identity = { launch: `${side} ${rep}`," in stamp
    assert "result.identity_faults.push(`${side} ${rep}: browser identity unreadable:" in stamp
    assert (
        "if (!identity.audio_output?.device) result.identity_faults.push(`${side} ${rep}: audio output device undeterminable:"
        in stamp
    )
    assert stamp.index("if (!identity.audio_output?.device)") < stamp.index("if (!result.identity) result.identity =")
    assert "identity: null, identity_faults: []," in src


_DRIFT = """
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
const [lab, chrome, mode] = process.argv.slice(1);
const { identityDrift, launchIdentity } = await import(path.join(lab, 'capture-meta.mjs'));
const { chromium } = createRequire(path.join(lab, '../../../apps/webui/frontend/package.json'))('playwright');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// this process's own descendants, by /proc parent links: never another browser's GPU process
const descendants = () => {
  const parent = new Map();
  for (const p of fs.readdirSync('/proc').filter((d) => /^[0-9]+$/.test(d))) {
    try {
      const st = fs.readFileSync(`/proc/${p}/stat`, 'utf8');
      parent.set(Number(p), Number(st.slice(st.lastIndexOf(')') + 2).split(' ')[1]));
    } catch {}
  }
  const out = [];
  const walk = (r) => { for (const [c, pp] of parent) if (pp === r) { out.push(c); walk(c); } };
  walk(process.pid);
  return out;
};
const isGpu = (p) => { try { return fs.readFileSync(`/proc/${p}/cmdline`, 'utf8').includes('--type=gpu-process'); } catch { return false; } };
const gpu = () => descendants().filter(isGpu);
const browser = await chromium.launch({ headless: true, executablePath: chrome, args: ['--autoplay-policy=no-user-gesture-required'] });
try {
  const stamped = await launchIdentity(browser);
  const control = await identityDrift(browser, stamped);
  const killed = [];
  let drift = null;
  if (mode === 'gpu') {
    // Chromium relaunches a crashed GPU process; after repeated crashes it gives up on that backend
    for (let i = 0; i < 6 && drift === null; i++) {
      for (const p of gpu()) { process.kill(p, 'SIGKILL'); killed.push(p); }
      await sleep(1500);
      drift = await identityDrift(browser, stamped);
    }
  } else {
    // the OS default output switched while the browser runs
    const { execFileSync } = await import('node:child_process');
    execFileSync(mode, ['set-default-sink', 'perflab_b'], { env: process.env });
    drift = await identityDrift(browser, stamped);
  }
  console.log(JSON.stringify({ control, drift, killed }));
} finally {
  await browser.close();
}
"""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="finds and kills the GPU process through /proc")
def test_a_gpu_process_lost_mid_launch_is_named_by_the_restamp() -> None:
    """Codex's case on real Chromium: one launch, stamped, then read again
    (control: unchanged, no drift). Its own GPU process is then killed until
    Chromium stops bringing back the stamped backend; the restamp before
    closing names the graphics stack as gone, though the launch stamp, like
    every other launch's, agreed. In this container the backend that comes
    back reports no GL renderer at all, so the re-read fails, which is a
    fault, never a pass."""
    out = _node_json(_DRIFT, str(LAB), _chromium(), "gpu", timeout=180)
    assert out["control"] is None, out
    assert out["killed"], out
    assert out["drift"] is not None and "gl_renderer" in out["drift"], out
    assert out["drift"].startswith(
        ("the browser identity changed during the launch (graphics.", "the browser identity could not be read again")
    ), out


def test_an_output_switched_mid_launch_is_named_by_the_restamp() -> None:
    """The same restamp on a real PulseAudio server: switching the OS default
    sink while the browser runs is named as audio_output.device; the
    unchanged re-read before it is the control."""
    pactl = shutil.which("pactl")
    with pulse_server() as env:
        assert pactl is not None
        out = _node_json(_DRIFT, str(LAB), _chromium(), str(Path(pactl).resolve()), env=env, timeout=180)
    assert out == {
        "control": None,
        "drift": "the browser identity changed during the launch (audio_output.device)",
        "killed": [],
    }, out


def test_every_ab_browser_and_the_driver_restamp_through_one_helper() -> None:
    """Source pin (abwin and the driver need live stacks to run): each A/B
    browser, warm-ups included, is restamped through identityDrift after its
    windows and before it closes, and a drift is an identity fault, as the
    driver's end-of-run check uses the same helper."""
    src = (LAB / "abwin.mjs").read_text(encoding="utf-8")
    side = src[src.index("async function runSide(") : src.index("const result = {")]
    assert side.index("await restampLaunch(browser, side, rep, identity);") < side.index("await browser.close();")
    warm = src[src.index("// Warm-up:") :]
    assert "const warmIdentity = await stampLaunch(browser, side, 'warm-up');" in warm
    assert warm.index("await restampLaunch(browser, side, 'warm-up', warmIdentity);") < warm.index(
        "await browser.close();"
    )
    restamp = src[src.index("async function restampLaunch(") :]
    restamp = restamp[: restamp.index("\n}\n")]
    assert "const why = await identityDrift(browser, stamped);" in restamp
    assert "if (why) result.identity_faults.push(`${side} ${rep}: ${why}`);" in restamp
    assert "identityDrift(browser, { graphics, audio_output: audioOutput })" in (LAB / "driver.mjs").read_text(
        encoding="utf-8"
    )


def test_ab_reports_only_resolved_deltas_and_classifies_incomplete_runs() -> None:
    ident = {"launch": "A warm-up", "graphics": {"gl_renderer": "r"}, "audio_output": {"sample_rate": 48000}}
    done = {
        "summary": {"idle": {}},
        "errors": [],
        "media": {"A": {}, "B": {}},
        "media_faults": [],
        "identity": ident,
        "identity_faults": [],
    }
    assert ab.classify(0, done) == ("OK", None)  # control: every launch on one identity gives a verdict
    # every browser launch's graphics stack and audio output is part of the answer
    for unstamped in ({k: v for k, v in done.items() if k != "identity_faults"}, {**done, "identity": None}):
        assert ab.classify(0, unstamped) == (
            "UNKNOWN",
            "abwin exit 0, ab.json records no browser launch identity (graphics, audio output)",
        )
    swift = {
        **done,
        "identity_faults": ["B 1: differs from A warm-up in graphics.gl_implementation, graphics.gl_renderer"],
    }
    assert ab.classify(0, swift) == (
        "UNKNOWN",
        "abwin exit 0, 1 browser launches ran on another graphics stack or audio output, or could not be read: "
        "B 1: differs from A warm-up in graphics.gl_implementation, graphics.gl_renderer",
    )
    # the bytes measured are part of the answer: unrecorded or changed inputs are UNKNOWN
    unhashed = {k: v for k, v in done.items() if k != "media_faults"}
    assert ab.classify(0, unhashed) == (
        "UNKNOWN",
        "abwin exit 0, ab.json records no input digests, so the measured bytes are unknown",
    )
    moved = {**done, "media_faults": ["B after rep 1: /api/v1/tracks/x/audio changed during the run"]}
    assert ab.classify(0, moved) == (
        "UNKNOWN",
        "abwin exit 0, 1 measured inputs changed or could not be hashed: "
        "B after rep 1: /api/v1/tracks/x/audio changed during the run",
    )
    assert ab.classify(137, {"rows": [1], "errors": []})[0] == "UNKNOWN"  # killed: no summary
    assert ab.classify(0, {**done, "incomplete": ["four-playing.renderer"]})[0] == "UNKNOWN"
    assert ab.classify(1, {**done, "errors": ["boom"]})[0] == "PARTIAL"
    assert ab.classify(2, done)[0] == "UNKNOWN"
    # a side whose tree changed during the run: complete windows are still no answer
    status, why = ab.classify(0, done, ["B: [UNKNOWN] stack ab-fix: HEAD moved"])
    assert status == "UNKNOWN" and "HEAD moved" in (why or ""), why
    assert ab.classify(0, done, []) == ("OK", None)  # control
    side = {"mean": 1.0}
    summary = {
        "idle-empty": {
            "renderer": {"A": {"mean": 5.0}, "B": {"mean": 2.0}, "delta": -3.0, "resolved": True, "noise_2se": 1.0},
            "gpu": {"A": side, "B": side, "delta": -0.5, "resolved": False, "noise_2se": 1.0},
            "engine": {"A": None, "B": side, "delta": None, "resolved": None, "incomplete": True},
        }
    }
    deltas, within = ab.resolved_deltas(summary)
    assert [d["metric"] for d in deltas] == ["renderer"] and within == 1
    assert (deltas[0]["A"], deltas[0]["B"]) == (5.0, 2.0)  # the means, not the stat dicts


_ABSTATS = """
const { compare, compareLoads, stat } = await import(process.argv[1]);
const load = (side, rep, deck) => ({ side, rep, deck, wall_ms: 100 + deck + rep + (side === 'B' ? 50 : 0) });
const loads = ['A', 'B'].flatMap((s) => [0, 1, 2].flatMap((r) => [1, 2, 3, 4].map((d) => load(s, r, d))));
console.log(JSON.stringify({
  resolved: compare(stat([10, 10.1, 9.9]), stat([20, 20.1, 19.9]), 2, 3),
  lostB: compare(stat([10, 10.1, 9.9]), stat([20, 20.1]), 2, 3),
  underFloor: compare(stat([9.96, 10, 10.04]), stat([10.02, 10.06, 10.1]), 1, 3),
  overFloor: compare(stat([9.96, 10, 10.04]), stat([10.16, 10.2, 10.24]), 1, 3),
  // 0.08 against a 2SE of ~0.065: just over the floor, so a stricter floor would miss it
  justOver: compare(stat([9.96, 10, 10.04]), stat([10.04, 10.08, 10.12]), 2, 3),
  loads: compareLoads(loads, 'wall_ms', 4, 3),
  loadLost: compareLoads(loads.filter((l) => !(l.side === 'B' && l.rep === 1 && l.deck === 4)), 'wall_ms', 4, 3),
}));
"""


def test_ab_delta_resolves_only_beyond_two_standard_errors_with_every_rep() -> None:
    out = _node_json(_ABSTATS, (LAB / "abstats.mjs").as_uri())
    assert out["resolved"]["resolved"] is True and out["resolved"]["incomplete"] is False  # control
    assert out["lostB"]["resolved"] is None and out["lostB"]["incomplete"] is True
    # decided on unrounded values: a 0.06 delta under a ~0.065 floor reads 0.1 yet does not resolve
    assert out["underFloor"]["delta"] == 0.1 and out["underFloor"]["resolved"] is False, out["underFloor"]
    assert out["overFloor"]["resolved"] is True
    assert out["justOver"]["resolved"] is True and out["justOver"]["noise_2se"] < out["justOver"]["delta"]
    assert out["loads"]["resolved"] is True and out["loads"]["A"]["n"] == 3
    assert out["loadLost"]["incomplete"] is True and out["loadLost"]["resolved"] is None


_PROCWIN = """
import { spawn } from 'node:child_process';
const { cpuWindow } = await import(process.argv[1]);
const busy = (ms) => spawn(process.execPath, ['-e', `const t=Date.now();while(Date.now()-t<${ms});`]);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// each case's helper is gone and reaped before the next window opens
const stop = (c) => new Promise((r) => { c.on('exit', r); c.kill(); });
const out = {};
{ const c = busy(4000); await sleep(300); out.steady = await cpuWindow(process.pid, null, 2); await stop(c); }
{ const p = cpuWindow(process.pid, null, 2); await sleep(400); const c = busy(4000); out.born = await p; await stop(c); }
{ busy(900); await sleep(300); out.exited = await cpuWindow(process.pid, null, 2); await sleep(500); }
{ const p = cpuWindow(process.pid, null, 2); await sleep(400); busy(300); out.flash = await p; }
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="procwin.mjs reads Linux /proc")
def test_cpu_window_counts_helpers_born_inside_it_and_voids_lost_ones() -> None:
    out = _node_json(_PROCWIN, (LAB / "procwin.mjs").as_uri())
    assert out["steady"]["other"] > 50 and out["steady"]["cpu_lifecycle"]["exited"] == 0  # control
    assert out["born"]["cpu_lifecycle"]["born"] >= 1 and out["born"]["other"] > 30  # counted from zero
    for case in ("exited", "flash"):  # its ticks are gone: unmeasured, never a saving
        assert out[case]["other"] is None and out[case]["chrome_total"] is None, out[case]


def test_ab_refuses_a_stack_whose_worktree_changed_since_up(tmp_path: Path) -> None:
    """ab.stack_drift on real worktrees: unchanged stacks pass; an edit to
    either side names that side; an unmeasurable stack is UNKNOWN, not a pass."""
    from tests.perf.test_perflab_manifest import _git_exe, _repo

    manifest = _load("manifest")
    git = _git_exe()
    stacks = {}
    for side in ("A", "B"):
        wt = tmp_path / side
        _repo(wt)
        browser = {"executable": sys.executable, "version": "149.0"}
        m = manifest.build(wt, tmp_path, Path(sys.executable), _node(), git, browser, library_mode="local")
        stacks[side] = {"worktree": str(wt), "git": git, "browser": sys.executable, "manifest": m}
    assert ab.stack_drift(stacks) is None  # control: nothing changed
    (tmp_path / "B/apps/webui/frontend/pnpm-lock.yaml").write_text("lock: 2\n")
    assert ab.stack_drift(stacks) == "B stack changed since up: dirty, pnpm_lock"
    assert ab.stack_drift({"A": {**stacks["A"], "worktree": str(tmp_path / "gone")}}).startswith(
        "A stack: cannot measure drift"
    )


_ROLES = """
const { roleOfCmdline } = await import(process.argv[1]);
const lines = JSON.parse(process.argv[2]);
console.log(JSON.stringify({ roles: lines.map(roleOfCmdline) }));
"""


def test_procwin_names_the_main_process_of_chrome_and_chromium_builds() -> None:
    lines = [
        "/usr/bin/chromium --user-data-dir=/tmp/x --hide-crash-restore-bubble",
        "/opt/pw-browsers/chromium-1200/chrome-linux/chrome --no-sandbox",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/usr/bin/chromium --type=renderer",
        "/usr/bin/chromium --type=gpu-process",
        "/usr/bin/node server.js",
    ]
    out = _node_json(_ROLES, (LAB / "procwin.mjs").as_uri(), json.dumps(lines))
    assert out["roles"] == ["browser", "browser", "browser", "renderer", "gpu", "other"], out


_LAUNCHERS = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from tests.perf.perflab_support import _load
stack, ab = _load("stack"), _load("ab")
try:
    vite = stack._node(Path(sys.argv[2]))
except ValueError as e:
    vite = f"refused: {e}"
runner, why = ab._runner()
print(json.dumps({"vite": vite, "abwin": runner[-1] if runner else f"refused: {why}"}))
"""


@pytest.mark.skipif(os.name == "nt", reason="the Node below the floor is stood in by a POSIX shell script")
def test_vite_and_abwin_launch_only_under_a_node_at_the_frontend_floor(tmp_path: Path) -> None:
    """A Node below engines.node can still start vite, so a bare `node` from
    PATH would publish numbers from an unsupported runtime. Both launch paths
    take the version-checked node and refuse an old one by name; the real node
    on PATH is accepted (control). The frontend is the real package.json (its
    engines floor) beside a vite package entry, so no install is needed."""
    fe = tmp_path / "frontend"
    (fe / "node_modules/vite").mkdir(parents=True)
    shutil.copyfile(REPO / "apps/webui/frontend/package.json", fe / "package.json")
    (fe / "node_modules/vite/package.json").write_text('{"bin": {"vite": "bin/vite.js"}}', encoding="utf-8")
    old = tmp_path / "bin"
    old.mkdir()
    (old / "node").write_text("#!/bin/sh\necho v18.0.0\n", encoding="utf-8")
    (old / "node").chmod(0o755)

    def launchers(path: str) -> dict:
        r = subprocess.run(
            [sys.executable, "-c", _LAUNCHERS, str(REPO), str(fe)],
            env={**os.environ, "PATH": path, "DISPLAY": ":99"},
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        return json.loads(r.stdout)

    refused = launchers(str(old))
    assert refused["vite"].startswith(f"refused: {old / 'node'}: Node 18.0.0 is below the frontend floor"), refused
    assert refused["abwin"].startswith(f"refused: {old / 'node'}: Node 18.0.0 is below the frontend floor"), refused
    real = shutil.which("node")
    assert real is not None, "no node on PATH for the control"
    ok = launchers(f"{Path(real).parent}{os.pathsep}{os.environ['PATH']}")
    assert ok == {"vite": str(Path(real).resolve()), "abwin": str(Path(real).resolve())}, ok


def test_abwin_hashes_each_sides_inputs_before_and_after_its_windows() -> None:
    """The A/B runs abwin.mjs, never driver.mjs, so it hashes its own inputs:
    each side once before the first window and again after each of its reps,
    with every per-track asset its pages requested (media.mjs, tested against
    the real engine in test_perflab_media.py)."""
    src = (LAB / "abwin.mjs").read_text(encoding="utf-8")
    loop = src[src.index("for (let rep = 0; rep < opts.reps; rep++)") :]
    before = src[: src.index("for (let rep = 0; rep < opts.reps; rep++)")]
    baseline = "for (const [side, url] of [['A', opts.a], ['B', opts.b]]) await checkMedia(side, url, 'before the windows', true);"
    assert baseline in before
    # the warm-up loads and plays the measured decks with the request listener on,
    # so every asset a window requests already has a baseline; one first seen in a
    # window is a fault, never a pass
    warm = before[before.index("// Warm-up:") :]
    assert warm.index("page.on('request'") < warm.index("type: 'load', deck: d, stable_id: opts.ids[d - 1]")
    assert "type: 'play', deck: d, playing: true" in warm
    assert "was first requested inside a window, with no baseline" in src
    assert loop.index("await runSide(side, url, pid, rep)") < loop.index(
        "await checkMedia(side, url, `after rep ${rep}`)"
    )
    assert "if (isTrackAsset(u.pathname)) assetRefs[side].add(u.pathname + u.search);" in src
    assert "mediaDigests(url, opts.ids, [...assetRefs[side]])" in src
    # the two sides' baselines are taken over one key set and must be identical
    # (mediaSidesDiffer, tested against two real engines in test_perflab_media.py)
    assert (
        before.index("const warmed = [...assetRefs.A, ...assetRefs.B];")
        < before.index("for (const side of ['A', 'B']) for (const ref of warmed) assetRefs[side].add(ref);")
        < before.index(baseline)
    )
    sides = "for (const why of mediaSidesDiffer(result.media.A ?? {}, result.media.B ?? {})) result.media_faults.push(`before the windows: ${why}`);"
    assert before.index(baseline) < before.index(sides)


_XVFB = """
import json, sys
sys.path.insert(0, sys.argv[1])
from tests.perf.perflab_support import _load
runner, why = _load("ab")._runner()
print(json.dumps({"runner": runner, "why": why}))
"""


@pytest.mark.skipif(os.name == "nt", reason="the stand-in xvfb-run is a POSIX shell script with exec bits")
def test_abwin_runs_xvfb_run_by_its_resolved_path_never_a_relative_lookup(tmp_path: Path) -> None:
    """ab.py launches abwin under xvfb-run found on PATH: an absolute PATH
    entry (here through a symlinked directory) is launched by the real file
    behind it; one reachable only through a relative PATH entry is refused by
    name, since it names another file per working directory."""
    real_dir = tmp_path / "real-bin"
    real_dir.mkdir()
    xvfb = real_dir / "xvfb-run"
    xvfb.write_text('#!/bin/sh\nexec "$@"\n', encoding="utf-8", newline="\n")
    xvfb.chmod(0o755)
    (tmp_path / "linked-bin").symlink_to(real_dir)
    node_dir = str(Path(_node()).parent)

    def runner(path: str) -> dict:
        r = subprocess.run(
            [sys.executable, "-c", _XVFB, str(REPO)],
            cwd=tmp_path,
            env={**os.environ, "PATH": path},
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        return dict(json.loads(r.stdout))

    absolute = runner(f"{tmp_path / 'linked-bin'}{os.pathsep}{node_dir}")
    assert absolute["runner"][0] == str(xvfb.resolve()) and absolute["runner"][1] == "-a", absolute
    relative = runner(f"linked-bin{os.pathsep}{node_dir}")
    assert relative == {
        "runner": None,
        "why": "xvfb-run is not on PATH as an absolute executable (found 'linked-bin/xvfb-run')",
    }, relative


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _engine(data: Path, port: int, log: Path) -> subprocess.Popen[bytes]:
    """The production engine as a perf-lab stack boots it (stack.stack_env,
    --data-dir), serving its real /api/v1/health on the given port."""
    with open(log, "a", encoding="utf-8") as out:
        p = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "apps.engine_core",
                "serve",
                "--data-dir",
                str(data),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=REPO,
            env=stack.stack_env(REPO, data, os.environ),
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    deadline = time.monotonic() + 60
    while not stack._wait_http(f"http://127.0.0.1:{port}/api/v1/health", 1):
        if p.poll() is not None or time.monotonic() > deadline:
            p.kill()
            pytest.fail(f"the engine did not start serving: {log.read_text(encoding='utf-8')[-2000:]}")
    return p


_OWNERSHIP = """
import json, sys
sys.path.insert(0, sys.argv[1])
from tests.perf.perflab_support import _load
print(json.dumps(_load("ab").stack_ownership({"A": "ab-base"})))
"""


@pytest.mark.skipif(os.environ.get("PERFLAB_STACK_E2E") != "1", reason="UNAVAILABLE: set PERFLAB_STACK_E2E=1")
def test_ab_refuses_a_stack_whose_vite_port_another_server_took(tmp_path: Path) -> None:
    """ab.stack_ownership over a stack the production `stack.py up` brought
    up from a fresh worktree of this HEAD (its own installs, claimed ports,
    engine and vite, and the state file up wrote): served by its own two
    processes it passes. Once its vite dies and another checkout's engine
    takes the vite port (answering the production health route through the
    stack's URL just as vite's proxy did), the side is named, by its vite
    alone, and the A/B is UNKNOWN, never measured under its manifest.
    Every step that reads the stack's scratch dir (stack.py up and down, and
    ab.stack_ownership) runs in its own process with an explicitly supplied
    environment; this process's environment is never altered.
    Opt-in like the stack test above: up installs real dependencies."""
    sha = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    wt = tmp_path / "wt"
    subprocess.run(["git", "-C", str(REPO), "worktree", "add", "--detach", str(wt), sha.stdout.strip()], check=True)
    env = {**os.environ, "PERFLAB_SCRATCH": str(tmp_path / "scratch")}
    run = lambda *a: subprocess.run(  # noqa: E731
        [sys.executable, str(LAB / "stack.py"), *a], env=env, capture_output=True, text=True, check=False, timeout=900
    )

    def ownership() -> str | None:
        """ab.stack_ownership as ab.py's own process runs it, under env."""
        r = subprocess.run(
            [sys.executable, "-c", _OWNERSHIP, str(REPO)],
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        return json.loads(r.stdout.strip().splitlines()[-1])

    procs: list[subprocess.Popen[bytes]] = []
    try:
        data = tmp_path / "data"
        data.mkdir()
        r = run("up", "--name", "ab-base", "--worktree", str(wt), "--data-src", str(data))
        assert r.returncode == 0, r.stderr
        state = json.loads(r.stdout.strip().splitlines()[-1])
        # the real contract: two processes on two ports, the page served through vite
        assert state["engine_pid"] != state["vite_pid"] and state["backend"] != state["frontend"], state
        assert state["url"] == f"http://127.0.0.1:{state['frontend']}"
        assert ownership() is None  # control: served by its own processes
        assert stack.stop_tree([state["vite_pid"]], state["create_times"]) == ([], [])
        for _ in range(100):
            if not stack._listening(state["frontend"]):
                break
            time.sleep(0.1)
        assert not stack._listening(state["frontend"]), "the stack's vite port still serves after its vite stopped"
        foreign = tmp_path / "data-foreign"
        (foreign / "state").mkdir(parents=True)
        procs.append(_engine(foreign, state["frontend"], tmp_path / "foreign.log"))
        # the stack's URL answers health again, from a server the stack never launched
        assert stack._wait_http(f"{state['url']}/api/v1/health", 10)
        why = ownership()
        assert why is not None and why.startswith("A stack ab-base is not the stack it launched (stack.py show exit 3)")
        assert "not from its own processes" in why and f"vite: pid {state['vite_pid']} " in why, why
        assert "engine:" not in why, why  # the engine still owns its port
    finally:
        for p in procs:
            p.terminate()
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=15)
        run("down", "--name", "ab-base")
        subprocess.run(["git", "-C", str(REPO), "worktree", "remove", "--force", str(wt)], check=False)


def test_ab_checks_ownership_before_and_after_the_windows() -> None:
    src = (LAB / "ab.py").read_text(encoding="utf-8")
    main = src[src.index("def main() -> int:") :]
    before = main.index("refused = refused or stack_drift(stacks) or stack_ownership(names)")
    assert (
        before
        < main.index('str(HERE / "abwin.mjs")')
        < main.index("drifted = stack_drift(stacks) or stack_ownership(names)")
        < main.index('_stack("down", "--name", name)')
    )


def test_ab_names_and_guards_its_measurement_harness(tmp_path: Path) -> None:
    """abwin.mjs, its statistics and the node and Playwright it runs on come
    from the harness checkout, not from either stack, so the report carries
    their identity: abwin's own stamp (harness.mjs, computed exactly as
    manifest.harness_digest) must match the digest ab.py took before and after
    the windows, or the A/B is UNKNOWN."""
    manifest = _load("manifest")
    real = manifest.harness_digest()
    stamp = _node_json(
        "const { harnessDigest, jsMeasurementDeps } = await import(process.argv[1]);"
        "import { createRequire } from 'node:module';"
        "const req = createRequire(process.argv[2]);"
        "console.log(JSON.stringify({ code: harnessDigest(), deps: jsMeasurementDeps(req) }));",
        str(LAB / "harness.mjs"),
        str(REPO / "apps/webui/frontend/package.json"),
    )
    assert stamp["code"] == real  # control: the two languages hash the same harness the same way
    done = {"harness": real, "measurement_deps": stamp["deps"], "harness_verified": True, "harness_fault": None}
    stamped = manifest.harness_stamp(())
    ident, why = ab.instrument(done, stamped, stamped)
    assert why is None and ident is not None
    assert ident["code"] == real and ident["deps"]["abwin"] == stamp["deps"] and ident["deps"]["ab"] == stamped[1]
    # a lab file edited while the windows ran: the digest after differs from the one before
    lab = tmp_path / "lab"
    shutil.copytree(LAB, lab, ignore=shutil.ignore_patterns("__pycache__"))
    assert manifest.harness_digest(lab) == real
    (lab / "abstats.mjs").write_text((lab / "abstats.mjs").read_text() + "\n// edited\n")
    edited = manifest.harness_digest(lab)
    assert edited != real
    assert ab.instrument(done, stamped, (edited, stamped[1])) == (
        None,
        f"the measurement harness changed during the A/B ({real[:12]} -> {edited[:12]})",
    )
    # ab.py's own libraries or environment moved between before and after
    shifted = (real, {**stamped[1], "instrument_env": {"NODE_OPTIONS": "--jitless"}})
    assert ab.instrument(done, stamped, shifted) == (
        None,
        "ab.py: the instrument's libraries or environment changed while it ran: instrument_env",
    )
    assert ab.instrument({**done, "harness": edited}, stamped, stamped)[1].startswith("abwin ran other harness code")
    for missing in ("harness", "measurement_deps"):
        got = ab.instrument({k: v for k, v in done.items() if k != missing}, stamped, stamped)
        assert got == (None, "ab.json records no harness digest or measurement_deps: the measuring code is unknown")
    # abwin's own verification: a moved stamp, and an ab.json abwin never finished (a per-rep write)
    fault = {**done, "harness": None, "measurement_deps": None, "harness_fault": "the lab code changed"}
    assert ab.instrument(fault, stamped, stamped) == (None, "abwin: the lab code changed")
    assert ab.instrument({**done, "harness_verified": False}, stamped, stamped)[1].startswith("abwin never verified")
    assert ab.instrument(None, stamped, stamped)[0] is None
    src = (LAB / "abwin.mjs").read_text(encoding="utf-8")
    assert "harness: startedAs.harness, measurement_deps: startedAs.measurement_deps" in src
    main = (LAB / "ab.py").read_text(encoding="utf-8")
    main = main[main.index("def main() -> int:") :]
    assert main.index("harness_before = stack_manifest.harness_stamp(())") < main.index("_stack(*up)")
    assert "instrument(ab, harness_before, stack_manifest.harness_stamp(()))" in main
    assert '"harness": harness,' in main


def test_vite_is_held_to_the_launched_worktrees_node_floor_not_the_harness_checkouts(tmp_path: Path) -> None:
    """The harness can launch another revision, whose frontend declares its own
    engines.node. vite runs that worktree's code, so its node is checked against
    THAT package.json: a floor no node meets is refused naming the fixture's
    package.json, while the same fixture at a floor the real node meets is
    accepted (control), so the refusal comes from the target's floor alone."""
    stack = _load("stack")
    real = shutil.which("node")
    assert real is not None, "no node on PATH for the control"

    def frontend(name: str, floor: str) -> Path:
        fe = tmp_path / name
        (fe / "node_modules/vite/bin").mkdir(parents=True)
        (fe / "package.json").write_text(json.dumps({"engines": {"node": floor}}), encoding="utf-8")
        (fe / "node_modules/vite/package.json").write_text(
            json.dumps({"bin": {"vite": "bin/vite.js"}}), encoding="utf-8"
        )
        return fe

    future = frontend("future", ">=999.0.0")
    with pytest.raises(ValueError, match="below the frontend floor") as refused:
        stack._vite_argv(future)
    assert str(future / "package.json") in str(refused.value), refused.value

    past = frontend("past", ">=1.0.0")
    assert stack._vite_argv(past) == [str(Path(real).resolve()), str(past / "node_modules/vite/bin/vite.js")]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="ab.py runs only on Linux (abwin reads /proc)")
def test_ab_clears_a_prior_runs_results_before_a_stack_that_will_not_come_up(tmp_path: Path) -> None:
    """A reused --out must not keep a prior run's report.json, ab.json or
    abwin.log when this run exits before writing its own: a consumer would read
    them as this invocation's evidence. The real ab.py, in a child process with
    an explicit environment, on a base "worktree" that is not a checkout, so
    the real stack.py refuses it before anything starts. Only ab's own files
    go; anything else in --out stays (control against clearing the directory)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("UNAVAILABLE: node is not on PATH, and ab.py refuses before --out without it")
    out = tmp_path / "out"
    out.mkdir()
    for owned in ab.OWNED:
        (out / owned).write_text('{"status": "OK"}', encoding="utf-8")
    (out / "notes.txt").write_text("operator's own file", encoding="utf-8")
    not_a_checkout = tmp_path / "plain"
    not_a_checkout.mkdir()
    env = {
        "PATH": str(Path(node).parent),
        "HOME": str(tmp_path),
        "DISPLAY": ":99",
        "PERFLAB_SCRATCH": str(tmp_path / "scratch"),
    }
    argv = [sys.executable, str(LAB / "ab.py"), "--base-worktree", str(not_a_checkout)]
    argv += ["--fix-worktree", str(not_a_checkout), "--data-src", str(tmp_path), "--ids", "a", "--out", str(out)]
    r = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=120, check=False)
    assert r.returncode == 2 and "A stack did not come up" in r.stderr and "is not a checkout" in r.stderr, r.stderr
    assert sorted(p.name for p in out.iterdir()) == ["notes.txt"]


def test_a_venv_startup_hook_makes_the_tree_dirty_and_an_installed_package_does_not(tmp_path: Path) -> None:
    """The engine's interpreter runs sitecustomize.py and every .pth in its own
    site-packages before the engine starts, so an unmanaged hook there changes
    what a stack executes while git calls the tree clean. The identity counts
    those startup hooks (a sitecustomize, a usercustomize, or any .pth) in the
    worktree's own .venv. Controls: an installed package module and a clean tree
    stay out of this identity."""
    wt = _git_repo(tmp_path / "wt")
    _ignore_like_the_repo(wt)
    site = wt / ".venv/lib/python3.12/site-packages"
    (site / "pkg").mkdir(parents=True)
    (site / "pkg/__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    state = {"worktree": str(wt), "tree": stack.tree_identity(wt)}
    assert not state["tree"]["dirty"] and stack.tree_drift(state) is None  # control: a clean tree and a package

    def untracked() -> list[str]:
        return stack.tree_identity(wt).get("untracked", [])

    assert untracked() == [], untracked()  # control: an installed package is governed by the lockfile
    (site / "sitecustomize.py").write_text("import builtins\nbuiltins.PERFLAB_HOOK = 1\n", encoding="utf-8")
    assert any(p.endswith("/sitecustomize.py") for p in untracked()), untracked()
    assert "sitecustomize.py" in (stack.tree_drift(state) or ""), stack.tree_drift(state)
    (site / "sitecustomize.py").unlink()
    (site / "zz_hook.pth").write_text("import os\n", encoding="utf-8")
    assert any(p.endswith("zz_hook.pth") for p in untracked()), untracked()
    (site / "zz_hook.pth").unlink()
    assert untracked() == [] and stack.tree_drift(state) is None, untracked()
