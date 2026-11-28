"""Launch plan, library selection and backend environment (Electron dev loop)."""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from apps.engine_core.parent_watch import PARENT_ENV
from scripts.electron_dev_config import (
    CDP_PORT_OFFSET,
    ELECTRON_DIR,
    FIXTURE_MODULE,
    REPO_ROOT,
    XVFB_SCREEN,
)


@dataclass(frozen=True)
class LaunchPlan:
    """How to start the Electron window. Pure data, so the guards are testable."""

    argv: list[str]
    env: dict[str, str]
    state_dir: Path
    cdp_port: int


def state_dir_for(frontend_port: int, tmp_root: Path | None = None, *, worktree: Path = REPO_ROOT) -> Path:
    """Per-worktree profile and shell-data root, stable across runs (R-2).

    Keyed by the worktree's resolved path as well as its port: a released port
    is later claimed by another worktree, which must not inherit this one's
    Chromium profile and local storage (Sol on #6830).
    """
    root = Path(tempfile.gettempdir()) if tmp_root is None else tmp_root
    tag = hashlib.sha256(str(worktree.resolve()).encode()).hexdigest()[:12]
    return root / f"opendj-electron-dev-{frontend_port}-{tag}"


def needs_virtual_display(platform: str, environ: dict[str, str]) -> bool:
    """R-3: only Linux without any display server gets xvfb-run."""
    if not platform.startswith("linux"):
        return False
    return not (environ.get("DISPLAY") or environ.get("WAYLAND_DISPLAY"))


def plan_launch(
    *,
    electron_binary: str,
    backend_port: int,
    frontend_port: int,
    environ: dict[str, str],
    platform: str,
    is_root: bool,
    xvfb_run: str | None,
    tmp_root: Path | None = None,
) -> LaunchPlan:
    """The Electron command line and environment for one worktree."""
    state = state_dir_for(frontend_port, tmp_root)
    cdp_port = frontend_port + CDP_PORT_OFFSET
    if cdp_port > 65535:
        raise SystemExit(
            f"[ERROR] frontend port {frontend_port} leaves no CDP port at +{CDP_PORT_OFFSET} "
            f"({cdp_port} > 65535); claim a frontend port at or below {65535 - CDP_PORT_OFFSET}"
        )
    # The claimed pair, never the one Just exported from `.env` before claim_ports() ran.
    env = with_ports(dict(environ), backend=backend_port, frontend=frontend_port)
    env["OPENDJ_ENGINE_ORIGIN"] = f"http://127.0.0.1:{frontend_port}"
    env["OPENDJ_REMOTE_DEBUGGING_PORT"] = str(cdp_port)
    # R-1: logs and shell health go here, never into the installed app's library.
    env["OPENDJ_SHELL_DATA_DIR"] = str(state / "shell-data")
    argv: list[str] = []
    if needs_virtual_display(platform, environ):
        if xvfb_run is None:
            raise SystemExit("[ERROR] no display and no xvfb-run on PATH: install xvfb, or set DISPLAY")
        argv += [xvfb_run, "-a", "-s", f"-screen 0 {XVFB_SCREEN}"]
    argv.append(electron_binary)
    if is_root:
        argv.append("--no-sandbox")  # R-4: Chromium refuses to sandbox as root
    # R-1/R-2: its own profile, so its own single-instance lock and storage.
    argv.append(f"--user-data-dir={state / 'user-data'}")
    argv.append(str(ELECTRON_DIR))
    return LaunchPlan(argv=argv, env=env, state_dir=state, cdp_port=cdp_port)


def library_mode_for(*, platform: str, current: str | None, explicit_library: bool) -> str | None:
    """The MDT_LIBRARY_MODE to set for the backend, or None to leave the environment alone.

    The engine requires an explicit mode off macOS (apps/shared/library_mode.py).
    Choosing `local` is safe only for a library this command was told to use
    (`--fixture` or `--data-dir`); for the worktree's own library a missing
    mode is the operator's decision, so it stops the run instead of guessing.
    """
    if platform.startswith("darwin") or current:
        return None
    if explicit_library:
        return "local"
    raise SystemExit(
        "[ERROR] MDT_LIBRARY_MODE is unset and this is not macOS. Set it (e.g. MDT_LIBRARY_MODE=local) to run "
        "against this worktree's library, or pass --fixture for a throwaway one."
    )


def backend_reuse_refusal(*, backend_up: bool, explicit_source: bool, origin: str) -> str | None:
    """Why a running backend must not be reused, or None when reuse is safe.

    A backend already on this worktree's port serves whatever library it was
    started with. Reusing it after `--fixture` or `--data-dir` would point the
    agent at that library, possibly a real one, under a throwaway assumption.
    """
    if backend_up and explicit_source:
        return (
            f"[ERROR] a backend already answers on {origin}, and it serves the library it was started with, "
            "not the one --fixture/--data-dir asked for. Stop it first, or drop the flag to reuse it."
        )
    return None


def _fixture_data_dir(frontend_port: int, env: dict[str, str]) -> Path:
    data_dir = state_dir_for(frontend_port) / "fixture-library"
    argv = [sys.executable, "-m", FIXTURE_MODULE, "--data-dir", str(data_dir), "--seed-playlists"]
    import scripts.electron_dev as electron_dev

    code = electron_dev._run_setup(argv, "fixture builder", service="fixture-build", cwd=REPO_ROOT, env=env)
    if code != 0:
        raise SystemExit(f"[ERROR] the fixture builder exited {code}")
    return data_dir


def with_ports(environ: dict[str, str], *, backend: int, frontend: int) -> dict[str, str]:
    """`environ` carrying the pair claim_ports() returned, never the pair inherited from Just.

    `set dotenv-load` exports the `.env` Just read before claim_ports() could
    rewrite it, so a copied or stale `.env` would otherwise reach Vite (which
    then refuses its own port check) and the backend (whose origin guard then
    rejects the newly claimed Vite origin) (Codex and Sol on #6830).
    """
    from apps.webui.port_config import BACKEND_ENV, FRONTEND_ENV

    return {**environ, BACKEND_ENV: str(backend), FRONTEND_ENV: str(frontend)}


def _backend_env(
    args: argparse.Namespace, *, backend_port: int, frontend_port: int, backend_up: bool
) -> dict[str, str]:
    """The environment a backend this run starts gets: the claimed ports, the library named and, off macOS, its mode."""
    env = with_ports(dict(os.environ), backend=backend_port, frontend=frontend_port)
    # The window registers through .engine.parent instead: this pid would arm the
    # backend's parent watch, and the backend would exit with every relaunch.
    env.pop(PARENT_ENV, None)
    if args.fixture:
        env["MDT_DATA_DIR"] = str(_fixture_data_dir(frontend_port, dict(env)))
    elif args.data_dir is not None:
        env["MDT_DATA_DIR"] = str(args.data_dir.resolve())
    # Only a backend this run starts needs a mode; a reused one already has its own.
    mode = (
        None
        if backend_up
        else library_mode_for(
            platform=sys.platform,
            current=env.get("MDT_LIBRARY_MODE"),
            explicit_library=args.fixture or args.data_dir is not None,
        )
    )
    if mode is not None:
        env["MDT_LIBRARY_MODE"] = mode
        print(f"[INFO] MDT_LIBRARY_MODE unset off macOS; using {mode} for the library you named", flush=True)
    return env
