"""crate_sync imports nothing from apps/agentbox/ (issue #5639).

``apps/agentbox/`` is withheld from the public mirror, and ``crate_sync`` imported
``apps.agentbox.crate_state`` inside five functions, so those paths raised
ImportError there. ``crate_state`` (pure snapshot, digest and apply code) now lives
in ``apps/shared``.

Regression one-liners:
  - if crate_sync imports any apps.agentbox module, at any depth, then broken
  - if crate_sync cannot run with apps.agentbox missing then broken
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CRATE_SYNC = REPO_ROOT / "apps" / "webui" / "crate_sync.py"


def _imported_modules(source: str) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def test_crate_sync_imports_nothing_from_apps_agentbox() -> None:
    """[if] crate_sync imports an apps.agentbox module anywhere [then] fail, [else stop]."""
    imported = _imported_modules(CRATE_SYNC.read_text(encoding="utf-8"))
    assert "apps.shared.crate_state" in imported
    assert [m for m in imported if m == "apps.agentbox" or m.startswith("apps.agentbox.")] == []
    assert not (REPO_ROOT / "apps" / "agentbox" / "crate_state.py").exists()


def test_crate_state_paths_run_without_apps_agentbox() -> None:
    """[if] crate_sync's crate_state paths need apps.agentbox [then] fail, [else stop]."""
    code = (
        "import sys\n"
        "sys.modules['apps.agentbox'] = None  # absent, as in the public tree\n"
        "from apps.webui import crate_sync\n"
        "from apps.shared.crate_state import normalise_manifest, snapshot_digest\n"
        "print('ok')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-3000:]
    assert proc.stdout.strip().endswith("ok")
