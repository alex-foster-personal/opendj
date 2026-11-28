"""Every lazily imported third-party module in apps/ resolves in the payload.

A function-level ``import boto3`` passes every unit test on a dev venv and
the payload's boot import check, then fails in the installed app the first
time a user reaches it. That is how cloud offload shipped with no boto3 and
the sampler shipped with no ffmpeg. This test reads every nested import in
apps/ statically and checks its distribution against the locked closure the
dmg build embeds (``locked_requirements``), so the class is caught at review.

- if apps/ imports boto3 inside a function and the payload closure lacks it,
  credentials/test answers ModuleNotFoundError in every installed app -> broken.
- if a new lazy third-party import lands that neither the closure nor
  NOT_IN_PAYLOAD names, it ships unresolvable and unnoticed -> broken.
- if a NOT_IN_PAYLOAD entry outlives the import it excuses, a stale claim
  stands in for a real audit -> broken.
- if a module is BOTH in the closure and excused, the excuse is wrong -> broken.
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from collections import defaultdict
from functools import cache
from pathlib import Path

import pytest

from scripts.build_engine_payload import EXCLUDED_DEPENDENCIES, locked_requirements

REPO_ROOT: Path = Path(__file__).resolve().parents[2]

# Import name -> distribution name, only where they differ beyond case and _/-.
IMPORT_DISTRIBUTION: dict[str, str] = {
    "AppKit": "pyobjc-framework-cocoa",
    "Foundation": "pyobjc-framework-cocoa",
    "Quartz": "pyobjc-framework-quartz",
    "acoustid": "pyacoustid",
    "rtmidi": "python-rtmidi",
    "sklearn": "scikit-learn",
    "sqlcipher3": "sqlcipher3-wheels",
    "yaml": "pyyaml",
}

# Lazily imported modules the payload deliberately does not carry, with the
# reason the installed app is still correct without them.
NOT_IN_PAYLOAD: dict[str, str] = {
    "_rb_waveform_native": "first-party native extension, optional fast path with a pure-Python fallback",
    "acoustid": f"EXCLUDED_DEPENDENCIES: {EXCLUDED_DEPENDENCIES['pyacoustid'][:60]}",
    "allin1": "structure analysis runner, runs in its own model venv, not the engine interpreter",
    "anthropic": "USB agent loop, a dev-only operator tool with no engine route",
    "beat_this": "beatgrid runner, runs in its own model venv, not the engine interpreter",
    "huggingface_hub": "CLAP genre runner, runs in its own model venv, not the engine interpreter",
    "madmom": "NEVER_SHIP: non-commercial model licence",
    "openwakeword": "OMITTED_OPTIONAL_EXTRAS voice",
    "pvporcupine": "voice wake word alternative, never declared, guarded by ImportError",
    "rtmidi": "opendj midi port listing, a developer CLI verb, the app reads MIDI through Electron",
    "skey": "key runner, runs in its own model venv, not the engine interpreter",
    "sounddevice": "OMITTED_OPTIONAL_EXTRAS voice",
    "transformers": "CLAP genre runner, runs in its own model venv, not the engine interpreter",
    "webrtcvad": "OMITTED_OPTIONAL_EXTRAS voice",
}


# ----- helpers ------------------------------------------------------------


def _normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _first_party_names() -> set[str]:
    return {p.stem for p in REPO_ROOT.iterdir() if (p / "__init__.py").exists() or p.suffix == ".py"}


def _nested_imports(tree: ast.AST) -> set[str]:
    """Top-level names imported anywhere below module scope (functions, try)."""
    found: set[str] = set()

    def walk(node: ast.AST, nested: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if nested and isinstance(child, ast.Import):
                found.update(alias.name.split(".")[0] for alias in child.names)
            elif nested and isinstance(child, ast.ImportFrom) and child.level == 0 and child.module:
                found.add(child.module.split(".")[0])
            walk(child, nested or isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Try)))

    walk(tree, False)
    return found


def _tracked_app_sources() -> list[Path]:
    """Tracked .py files only: untracked trees (node_modules, build output) never ship as engine code."""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--", "apps/*.py"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout
    return sorted(REPO_ROOT / name for name in listed.split("\0") if name)


@cache
def _lazy_third_party_imports() -> dict[str, frozenset[str]]:
    skip = set(sys.stdlib_module_names) | _first_party_names() | {"__future__"}
    sites: dict[str, set[str]] = defaultdict(set)
    for path in _tracked_app_sources():
        for module in _nested_imports(ast.parse(path.read_text(encoding="utf-8"))):
            if module not in skip:
                sites[module].add(str(path.relative_to(REPO_ROOT)))
    return {module: frozenset(paths) for module, paths in sites.items()}


@cache
def _payload_distributions() -> frozenset[str]:
    entries, _dropped = locked_requirements(REPO_ROOT)
    return frozenset(_normalise(entry.name) for entry in entries)


def _distribution_for(module: str) -> str:
    return _normalise(IMPORT_DISTRIBUTION.get(module, module))


# ----- tests --------------------------------------------------------------


@pytest.mark.requirement("PAYLOAD-16588")
def test_every_lazy_third_party_import_resolves_in_the_payload() -> None:
    """[if] apps/ lazily imports a module the payload lacks and nobody excused [then] this fails naming it, [else stop]."""
    payload = _payload_distributions()
    missing = {
        module: sorted(paths)[:3]
        for module, paths in _lazy_third_party_imports().items()
        if module not in NOT_IN_PAYLOAD and _distribution_for(module) not in payload
    }
    assert not missing, (
        "lazily imported in apps/ but absent from the payload closure (add its extra to "
        f"REQUESTED_OPTIONAL_EXTRAS, or excuse it in NOT_IN_PAYLOAD with a reason): {missing}"
    )


@pytest.mark.requirement("PAYLOAD-16588")
def test_cloud_offload_sdk_is_in_the_payload() -> None:
    """[if] boto3 or botocore drop out of the payload closure [then] cloud offload is dead and this fails, [else stop]."""
    payload = _payload_distributions()
    assert {"boto3", "botocore"} <= payload
    assert "boto3" not in NOT_IN_PAYLOAD and "botocore" not in NOT_IN_PAYLOAD


@pytest.mark.requirement("PAYLOAD-16588")
def test_no_payload_exception_is_stale_or_contradicted() -> None:
    """[if] an exception outlives its import or the payload carries it anyway [then] this fails, [else stop]."""
    imported = _lazy_third_party_imports()
    stale = sorted(set(NOT_IN_PAYLOAD) - set(imported))
    assert not stale, f"NOT_IN_PAYLOAD names modules apps/ no longer lazily imports: {stale}"
    payload = _payload_distributions()
    contradicted = sorted(m for m in NOT_IN_PAYLOAD if _distribution_for(m) in payload)
    assert not contradicted, f"NOT_IN_PAYLOAD excuses modules the payload does carry: {contradicted}"


@pytest.mark.requirement("PAYLOAD-16588")
def test_the_scanner_sees_a_function_level_import() -> None:
    """[if] the scan misses a nested import or counts a module-level one [then] this fails, [else stop]."""
    tree = ast.parse("import toplevel_mod\ndef f():\n    import lazy_mod\n    from lazy_pkg.sub import x\n")
    assert _nested_imports(tree) == {"lazy_mod", "lazy_pkg"}
