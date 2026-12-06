"""No interpreter the installed app starts may write bytecode into its own bundle (INSTALL-17254).

The payload lives inside a signed .app. Every payload launcher exports
``PYTHONDONTWRITEBYTECODE=1`` and children inherit it, which keeps Python from
writing ``__pycache__`` beside the bundled stdlib and app source. Two kinds of
spawn escape that, and each broke the 1.0.0-alpha.3 bundle seal once:

* an isolation flag. ``-I`` and ``-E`` make the interpreter ignore every
  ``PYTHON*`` variable, so the child needs ``-B`` itself (#17238 the engine's
  bounded-open probe, #17253 the Electron shell's flock probe);
* a fresh environment that drops what the launcher exported (the flock probe
  also passed ``{PATH}`` alone).

This is a source scan of everything the payload and the shell ship: the
engine's Python (``apps/``, plus the worker scripts staged into the payload),
the Electron shell's TypeScript, the shipped Rust and the payload launcher
templates. A new interpreter spawn that could write bytecode fails here, naming
the file and line. The acceptance check ``bundle_unchanged`` is the runtime
net: it compares the bundle after launch, quit, relaunch and jobs.

[if] a shipped interpreter spawn passes -I or -E without -B, or drops the launcher's environment [then] this scan fails naming the file and line, [else stop].
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

pytestmark = pytest.mark.requirement("INSTALL-17254")

REPO = Path(__file__).resolve().parents[2]

# Flags that make the interpreter ignore PYTHONDONTWRITEBYTECODE.
ENV_IGNORING_FLAGS = frozenset({"-I", "-E"})

SPAWN_FUNCS = frozenset(
    {
        "run",
        "Popen",
        "call",
        "check_call",
        "check_output",
        "create_subprocess_exec",
        "execv",
        "execve",
        "execvp",
        "execvpe",
        "spawnv",
        "spawnve",
        "posix_spawn",
    }
)
SPAWN_MODULES = frozenset({"subprocess", "os", "asyncio"})

# Developer tools under apps/ that run a non-Python binary with a pared-down env.
# Every other spawn in shipped Python keeps the launcher's environment, because a
# job runner's argv is often built far from its Popen and may be an interpreter.
SANITISED_ENV_SPAWNS = {
    "apps/launcher/scripts/latency_check.py": "dev benchmark, runs cargo",
    "apps/track-catcher-mac/scripts/snapshots.py": "dev snapshot script, runs the Swift track-catcher binary",
}

# Words that mark an argv or command expression as a Python interpreter.
INTERPRETER_MARKERS = ("sys.executable", "python", "_PYTHON")


def _payload_worker_scripts() -> list[Path]:
    from apps.stems.worker_launch import PAYLOAD_WORKER_SCRIPTS

    scripts = [REPO / relative for relative in PAYLOAD_WORKER_SCRIPTS]
    scripts.append(REPO / "scripts" / "vocal_region_worker.py")
    return scripts


def shipped_python_files() -> list[Path]:
    """The engine source the payload stages: ``apps/`` (tests excluded) and the staged worker scripts."""
    files = [
        path
        for path in (REPO / "apps").rglob("*.py")
        if "tests" not in path.relative_to(REPO).parts
        and not path.name.startswith("test_")
        and "node_modules" not in path.parts
    ]
    return sorted(set(files) | {p for p in _payload_worker_scripts() if p.is_file()})


def _rel(path: Path) -> str:
    return str(path.relative_to(REPO)) if path.is_relative_to(REPO) else path.name


@dataclass(frozen=True)
class Finding:
    where: str
    problem: str

    def __str__(self) -> str:
        return f"{self.where}: {self.problem}"


def _is_os_environ(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "environ"
        and isinstance(node.value, ast.Name)
        and node.value.id == "os"
    )


def _mentions_interpreter(source: str) -> bool:
    return any(marker in source for marker in INTERPRETER_MARKERS)


def _str_consts(node: ast.AST) -> list[str]:
    if isinstance(node, (ast.List, ast.Tuple)):
        return [elt.value for elt in node.elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)]
    return []


class _Module:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.source = path.read_text(encoding="utf-8")
        self.tree = ast.parse(self.source, filename=str(path))
        self.parents: dict[ast.AST, ast.AST] = {}
        for parent in ast.walk(self.tree):
            for child in ast.iter_child_nodes(parent):
                self.parents[child] = parent
        self.functions = {
            node.name: node for node in self.tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }

    def where(self, node: ast.AST) -> str:
        return f"{_rel(self.path)}:{getattr(node, 'lineno', 0)}"

    def text(self, node: ast.AST) -> str:
        return ast.get_source_segment(self.source, node) or ""

    def scope(self, node: ast.AST) -> ast.AST:
        current = self.parents.get(node)
        while current is not None and not isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
            current = self.parents.get(current)
        return current if current is not None else self.tree

    def assigned(self, name: str, scope: ast.AST) -> list[ast.AST]:
        values: list[ast.AST] = []
        for node in ast.walk(scope):
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
                values.append(node.value)
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == name
                and node.value is not None
            ):
                values.append(node.value)
        return values

    def env_keeps_no_bytecode(self, node: ast.AST, scope: ast.AST, depth: int = 0) -> bool:
        """True when ``env=`` inherits the launcher's environment or sets PYTHONDONTWRITEBYTECODE."""
        if depth > 4:
            return False
        if isinstance(node, ast.Constant) and node.value is None:
            return True
        if _is_os_environ(node):
            return True
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if key is None and self.env_keeps_no_bytecode(value, scope, depth + 1):
                    return True
                if isinstance(key, ast.Constant) and key.value == "PYTHONDONTWRITEBYTECODE":
                    return True
            return False
        if isinstance(node, ast.Call):
            func = node.func
            # os.environ.copy(), dict(os.environ, ...), {**os.environ}.copy()
            if isinstance(func, ast.Attribute) and func.attr == "copy":
                return self.env_keeps_no_bytecode(func.value, scope, depth + 1)
            if isinstance(func, ast.Name) and func.id == "dict" and node.args:
                return self.env_keeps_no_bytecode(node.args[0], scope, depth + 1)
            if isinstance(func, ast.Name) and func.id in self.functions:
                target = self.functions[func.id]
                returns = [r.value for r in ast.walk(target) if isinstance(r, ast.Return) and r.value is not None]
                return bool(returns) and all(self.env_keeps_no_bytecode(r, target, depth + 1) for r in returns)
            return False
        if isinstance(node, ast.Name):
            values = self.assigned(node.id, scope) or self.assigned(node.id, self.tree)
            return bool(values) and all(self.env_keeps_no_bytecode(v, scope, depth + 1) for v in values)
        return False

    def argv_text(self, node: ast.AST, scope: ast.AST) -> str:
        """The argv expression's source, plus what a bare name was assigned in its scope."""
        text = self.text(node)
        if isinstance(node, ast.Name):
            text += " " + " ".join(self.text(v) for v in self.assigned(node.id, scope))
        return text


def scan_python(paths: list[Path]) -> tuple[list[Finding], int]:
    """Every isolated-flag argv without -B, and every spawn whose env drops the launcher's."""
    findings: list[Finding] = []
    spawns = 0
    for path in paths:
        module = _Module(path)
        for node in ast.walk(module.tree):
            # Rule 1: an interpreter argv literal with -I/-E carries -B.
            if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
                consts = _str_consts(node)
                if ENV_IGNORING_FLAGS & set(consts) and _mentions_interpreter(module.text(node.elts[0])):
                    if "-B" not in consts:
                        findings.append(
                            Finding(
                                module.where(node),
                                f"interpreter argv {module.text(node)[:120]} "
                                "passes -I/-E, which ignore PYTHONDONTWRITEBYTECODE, without -B",
                            )
                        )
            # Rule 2: any spawn with env= keeps PYTHONDONTWRITEBYTECODE (its argv may be an interpreter built elsewhere).
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None
            if name not in SPAWN_FUNCS:
                continue
            if isinstance(func, ast.Attribute) and not (
                isinstance(func.value, ast.Name) and func.value.id in SPAWN_MODULES
            ):
                continue
            scope = module.scope(node)
            if _mentions_interpreter(module.argv_text(node.args[0], scope)):
                spawns += 1
            env = next((k.value for k in node.keywords if k.arg == "env"), None)
            if _rel(path) in SANITISED_ENV_SPAWNS:
                continue
            if env is not None and not module.env_keeps_no_bytecode(env, scope):
                findings.append(
                    Finding(
                        module.where(node),
                        f"spawn passes env={module.text(env)[:80]}, "
                        "which drops the launcher's PYTHONDONTWRITEBYTECODE: spread os.environ "
                        "or set it, or pass -B",
                    )
                )
    return findings, spawns


# ----- the Electron shell (TypeScript) -------------------------------------------------
ELECTRON_SRC = REPO / "apps" / "desktop" / "electron" / "src"
_TS_STRING_ARRAY = re.compile(r"\[([^\[\]]*)\]")
_TS_SPAWN_CALL = re.compile(r"\b(spawn|spawnSync|execFile|execFileSync|fork|spawnChild)\(\s*([^,\)]+)")
# The interpreter spawns the shell makes, each with the function that builds its argv.
TS_INTERPRETER_SPAWNS = {"launch.ts": "flockProbeArgs"}


def scan_typescript(src: Path = ELECTRON_SRC) -> list[Finding]:
    findings: list[Finding] = []
    for path in sorted(src.rglob("*.ts")):
        text = path.read_text(encoding="utf-8")
        rel = _rel(path)
        for match in _TS_STRING_ARRAY.finditer(text):
            items = {item.strip().strip("'\"") for item in match.group(1).split(",")}
            if ENV_IGNORING_FLAGS & items and "-B" not in items:
                line = text.count("\n", 0, match.start()) + 1
                findings.append(Finding(f"{rel}:{line}", f"argv [{match.group(1)[:80]}] passes -I/-E without -B"))
        for match in _TS_SPAWN_CALL.finditer(text):
            if "python" not in match.group(2).lower():
                continue
            line = text.count("\n", 0, match.start()) + 1
            builder = TS_INTERPRETER_SPAWNS.get(path.name)
            if builder is None or builder not in text[match.start() : match.start() + 200]:
                findings.append(
                    Finding(
                        f"{rel}:{line}",
                        "a new Python interpreter spawn in the Electron shell: "
                        "build its argv with -B in a named function, test it, and register it "
                        "in TS_INTERPRETER_SPAWNS",
                    )
                )
    return findings


def ts_builder_args_carry_b(src: Path = ELECTRON_SRC) -> list[Finding]:
    """Each registered argv builder returns an array literal holding -B."""
    findings: list[Finding] = []
    for file_name, builder in TS_INTERPRETER_SPAWNS.items():
        text = (src / file_name).read_text(encoding="utf-8")
        body = re.search(rf"function {builder}\([^)]*\)[^{{]*\{{(.*?)\n\}}", text, re.S)
        if body is None or "'-B'" not in body.group(1):
            findings.append(Finding(f"{src.relative_to(REPO)}/{file_name}", f"{builder} does not return -B"))
    return findings


# ----- shipped Rust and launcher templates ---------------------------------------------
SHIPPED_RUST = [REPO / "apps" / "audio-engine" / "src", REPO / "apps" / "desktop" / "native"]
_RUST_COMMAND = re.compile(r"Command::new\(([^)]*)\)((?:\s*\.\w+\([^;]*?\))*)", re.S)


def scan_rust(roots: list[Path] = SHIPPED_RUST) -> list[Finding]:
    findings: list[Finding] = []
    for root in roots:
        for path in sorted(root.rglob("*.rs")):
            text = path.read_text(encoding="utf-8")
            for match in _RUST_COMMAND.finditer(text):
                if "python" in match.group(1).lower() and '"-B"' not in match.group(2):
                    line = text.count("\n", 0, match.start()) + 1
                    findings.append(
                        Finding(
                            f"{path.relative_to(REPO)}:{line}", 'Rust spawns a Python interpreter without .arg("-B")'
                        )
                    )
    return findings


LAUNCHER_TEMPLATES = [REPO / "scripts" / "build_engine_payload.py", REPO / "scripts" / "payload_beatgrid.py"]
_EXEC_LINE = re.compile(r"""exec "\$payload/runtime/bin/python3"([^\n]*)""")


def scan_launchers(paths: list[Path] = LAUNCHER_TEMPLATES) -> list[Finding]:
    findings: list[Finding] = []
    for path in paths:
        text = path.read_text(encoding="utf-8")
        if "PYTHONDONTWRITEBYTECODE=1" not in text:
            findings.append(
                Finding(str(path.relative_to(REPO)), "launcher template no longer exports PYTHONDONTWRITEBYTECODE=1")
            )
        for match in _EXEC_LINE.finditer(text):
            flags = set(match.group(1).split())
            if ENV_IGNORING_FLAGS & flags and "-B" not in flags:
                line = text.count("\n", 0, match.start()) + 1
                findings.append(
                    Finding(f"{path.relative_to(REPO)}:{line}", "launcher execs python with -I/-E without -B")
                )
    return findings


# ----- tests ---------------------------------------------------------------------------
def test_shipped_python_spawns_never_write_bytecode() -> None:
    findings, spawns = scan_python(shipped_python_files())
    assert spawns >= 6, f"the scan found only {spawns} interpreter spawns: it has gone blind"
    assert not findings, "\n".join(map(str, findings))


def test_electron_shell_python_spawns_never_write_bytecode() -> None:
    findings = scan_typescript() + ts_builder_args_carry_b()
    assert not findings, "\n".join(map(str, findings))


def test_shipped_rust_and_launchers_never_write_bytecode() -> None:
    findings = scan_rust() + scan_launchers()
    assert not findings, "\n".join(map(str, findings))


# ----- the scanner catches what broke the alpha.3 bundle -------------------------------
@pytest.mark.parametrize(
    ("source", "caught"),
    [
        ('import subprocess, sys\nsubprocess.run([sys.executable, "-I", "-S", "-c", "pass"])\n', True),
        ('import subprocess, sys\nsubprocess.run([sys.executable, "-I", "-S", "-B", "-c", "pass"])\n', False),
        ('import subprocess, sys\nsubprocess.run([sys.executable, "-m", "x"], env={"PATH": "/usr/bin"})\n', True),
        (
            'import os, subprocess, sys\nsubprocess.run([sys.executable, "-m", "x"], env={**os.environ, "A": "1"})\n',
            False,
        ),
        (
            'import os, subprocess, sys\ndef f():\n    env = os.environ.copy()\n    env["A"] = "1"\n'
            '    subprocess.run([sys.executable, "-m", "x"], env=env)\n',
            False,
        ),
        (
            'import subprocess, sys\ndef f():\n    env = {"PATH": "/bin"}\n'
            '    argv = [sys.executable, "-m", "x"]\n    subprocess.Popen(argv, env=env)\n',
            True,
        ),
        (
            'import subprocess, sys\nsubprocess.run([sys.executable, "-m", "x"], '
            'env={"PATH": "/bin", "PYTHONDONTWRITEBYTECODE": "1"})\n',
            False,
        ),
        ('import subprocess\nsubprocess.run(["grep", "-E", "x"], env={"PATH": "/bin"})\n', True),
        ('import subprocess\nsubprocess.run(["grep", "-E", "x"])\n', False),
    ],
)
def test_python_scan_catches_isolated_or_env_dropping_spawns(tmp_path: Path, source: str, caught: bool) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text(source, encoding="utf-8")
    findings, _ = scan_python([probe])
    assert bool(findings) is caught, findings


def test_typescript_scan_catches_the_17253_flock_probe(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "launch.ts").write_text(
        "export function flockProbe(python: string, lock: string) {\n"
        "\tconst result = spawnSync(python, ['-I', '-c', FLOCK_PROBE, lock], { env });\n}\n",
        encoding="utf-8",
    )
    caught = scan_typescript(src)
    assert any("-I/-E without -B" in f.problem for f in caught)
    assert any("new Python interpreter spawn" in f.problem for f in caught)
