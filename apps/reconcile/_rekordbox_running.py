"""Shared Rekordbox-process guard for reconcile live writers.

``apps.reconcile.apply`` and ``apps.reconcile.remove_track`` both import
``_rekordbox_running`` from here so monkeypatch targets on those modules
stay resolvable.
"""

from __future__ import annotations

import subprocess

from rich.console import Console

console = Console(width=120)


def _rekordbox_running() -> bool:
    """True if any process matches ``rekordbox`` via pgrep -if."""
    try:
        r = subprocess.run(
            ["pgrep", "-if", "rekordbox"],
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        console.print("[yellow]pgrep not available — cannot verify RB is closed.[/yellow]")
        return False
    return r.returncode == 0 and bool(r.stdout.strip())
