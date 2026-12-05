"""Shared PATH lookup for helpers that must fail by naming the missing program.

Callers use either :func:`resolve_on_path`, which raises ``SystemExit`` with the
``[ERROR] ...`` sentence CI gates expect, or :func:`require_on_path` with a
caller-supplied exception type and message (git/pnpm wrappers in scripts).

The implementation belongs to ``apps.shared.program_path``. This module delegates to it
at call time, so a tree that carries ``scripts/`` alone (a merge-base overlay of the
quality gate) can still import it. Gates run as bare files need the repository root on
``PYTHONPATH``; e2e.yml sets it on those steps.
"""

from __future__ import annotations

import shutil

__all__ = ["require_on_path", "resolve_on_path", "shutil"]


def require_on_path(name: str, exc_type: type[BaseException], message: str) -> str:
    """Delegate to :func:`apps.shared.program_path.require_on_path`, imported at call time."""
    from apps.shared.program_path import require_on_path as shared_require_on_path

    return shared_require_on_path(name, exc_type, message)


def resolve_on_path(name: str, *, without: str) -> str:
    """The path of ``name`` on PATH, or SystemExit naming it and ``without``."""
    return require_on_path(
        name,
        SystemExit,
        f"[ERROR] {name} is not on PATH; {without} cannot run without it",
    )
