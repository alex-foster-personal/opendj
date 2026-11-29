"""Register DJ-app setup imports with the existing CLI worker chassis."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from apps.adapters.library_import import VENDORS
from apps.engine_core.jobs.runner import register_worker
from apps.engine_core.setup.jobs import SetupPayloadError

SETUP_DJ_IMPORT_KIND = "setup.import-dj-app"


def build_dj_import_argv(payload: dict[str, Any]) -> list[str]:
    """Validate explicit vendor/source arguments before enqueue or spawn."""
    vendor = payload.get("vendor")
    if not isinstance(vendor, str) or vendor not in VENDORS:
        raise SetupPayloadError(f"vendor must be one of {VENDORS}, got {vendor!r}")
    source = payload.get("source")
    if not isinstance(source, str) or not source.strip():
        raise SetupPayloadError("source must be a non-empty string")
    path = Path(source)
    if not path.is_absolute() or ".." in path.parts:
        raise SetupPayloadError("source must be an absolute path with no '..' segment")
    return [sys.executable, "-m", "apps.engine_core.setup.dj_app_worker", vendor, "--source", source, "--write"]


register_worker(SETUP_DJ_IMPORT_KIND, build_dj_import_argv)

__all__ = ["SETUP_DJ_IMPORT_KIND", "build_dj_import_argv"]
