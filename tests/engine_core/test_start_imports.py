"""PERF-16150: engine start does not import jsonschema.

jsonschema's import compiles rfc3987_syntax's grammar, 0.5 s of every engine start
(PERF-MON16 round 12). The set modules that validate with it import it where they
validate, so the engine app imports without it.

[if] apps.engine_core.app is imported in a fresh interpreter [then] jsonschema is not
    in sys.modules [else stop]
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_engine_app_import_leaves_jsonschema_unloaded() -> None:
    probe = (
        "import sys, apps.engine_core.app; "
        "loaded = sorted(m for m in sys.modules if m == 'jsonschema' or m.startswith('jsonschema.')); "
        "print(','.join(loaded))"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe], cwd=REPO_ROOT, capture_output=True, text=True, check=True, timeout=120
    )
    assert result.stdout.strip() == "", (
        "if jsonschema is loaded then a module on the engine start path imports it at module level, "
        f"costing about 0.5 s per start: {result.stdout.strip()}"
    )
