"""Paths and timing constants for the Electron dev loop."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ELECTRON_DIR = REPO_ROOT / "apps" / "desktop" / "electron"
FRONTEND_DIR = REPO_ROOT / "apps" / "webui" / "frontend"
FIXTURE_MODULE = "apps.webui.frontend.tests.e2e.support.deckload_fixture"

#: CDP port = the worktree's claimed frontend port plus this, so every
#: worktree gets its own (frontend ports are unique per worktree).
CDP_PORT_OFFSET = 20000
XVFB_SCREEN = "1920x1200x24"
WATCH_POLL_S = 0.5
#: A started backend whose health stays down this long ends the run (R-7): long
#: enough for a uvicorn reload to restart its worker, short enough to fail fast.
BACKEND_DOWN_GRACE_S = 20.0
BACKEND_PROBE_S = 2.0
READY_TIMEOUT_S = 180.0
