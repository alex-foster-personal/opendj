"""The Electron inner loop: edit, see it in the real shell, let an agent drive it.

Usage::

    just electron-dev                    # this worktree's data dir, as webui-backend uses
    just electron-dev --fixture          # a throwaway two-track library (cloud agents)
    just electron-dev --data-dir PATH    # any library you name

One command brings up, on this worktree's claimed ports:

- the reloadable FastAPI daemon (``apps.webui.server --reload``), so Python
  edits restart the API;
- Vite's dev server, so a ``.svelte`` / ``.ts`` edit reaches the window by HMR
  (measured Wed 7 Oct 2026 in the cloud: 62-170 ms, page state kept);
- the unpackaged Electron shell pointed at the Vite origin
  (``OPENDJ_ENGINE_ORIGIN``), with its CDP port open
  (``OPENDJ_REMOTE_DEBUGGING_PORT``) so ``apps/desktop/mcp/webview-mcp.ts``,
  chrome-devtools-mcp or Playwright ``connectOverCDP`` can drive it;
- a watcher on ``apps/desktop/electron/src``: a shell edit is rebuilt and the
  window relaunched, since the main process cannot hot-reload.

A backend or Vite already answering on the claimed port is reused, not
restarted, and left running on exit, except that --fixture or --data-dir
refuses to reuse a backend (R-5). What this command started, it stops, the
whole process tree on every platform (R-6).

REQUIREMENTS
  R-1 Never touch the installed app's library or profile.             [done, test]
      [if the plan omits --user-data-dir or OPENDJ_SHELL_DATA_DIR then
       the dev window shares the installed Open DJ's single-instance lock
       (it exits at once) and writes its logs into that app's library]
  R-2 One isolated window per worktree.                                [done, test]
      [if two worktrees derive the same CDP port or profile dir then
       agents drive each other's window; the profile is keyed by the
       worktree's path too, since a released port is claimed again]
  R-3 Headless on a Linux box with no display.                         [done, test]
      [if DISPLAY and WAYLAND_DISPLAY are unset on Linux then the shell runs
       under xvfb-run, else under nothing]
  R-4 Root (cloud containers) adds --no-sandbox, nobody else does.     [done, test]
  R-5 An explicit library is the one the window gets.                 [done, test]
      [if --fixture or --data-dir is given and a backend already answers
       then refuse, since that backend serves whatever it was started with]
  R-6 Stopping ends whole process trees.                              [done, test]
      [POSIX signals the child's process group; Windows runs taskkill /T]
  R-7 A reused server is this worktree's, and a dead one stops the run. [done, test]
      [a server is reused only when it serves this library AND its listening
       process runs from this checkout (unreadable means refused); a backend
       or Vite this command started that exits ends the run with status 1,
       and so does a started backend whose /api/v1/health stays down past
       BACKEND_DOWN_GRACE_S, the uvicorn reload worker having died under a
       still-running reloader]
  R-8 The window is in the perf monitor's process family.            [done, test]
      [the window's pid is written to .engine.parent (mode 0600) in the
       backend's data dir after each start or relaunch and removed on exit,
       only for a backend this run owns; the backend never gets
       OPENDJ_PARENT_PID, which would stop it whenever the window exits]
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import types
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

import psutil

from apps.shared.process_groups import (
    GROUPS_SUPPORTED,
    group_alive,
    group_gone_within,
    group_held_by,
    live_group_members,
    stop_tree,
)
from scripts.electron_dev_config import REPO_ROOT as _REPO_ROOT_FOR_REBIND
from scripts.electron_dev_shell import child_env as _child_env_for_rebind
from scripts.server_owner_guard import process_namespace as _process_namespace_for_rebind

# Names rebound process helpers resolve on this module.
REPO_ROOT = _REPO_ROOT_FOR_REBIND
child_env = _child_env_for_rebind
process_namespace = _process_namespace_for_rebind


from scripts.electron_dev_config import (  # noqa: F401
    BACKEND_DOWN_GRACE_S,
    BACKEND_PROBE_S,
    CDP_PORT_OFFSET,
    ELECTRON_DIR,
    FIXTURE_MODULE,
    FRONTEND_DIR,
    READY_TIMEOUT_S,
    REPO_ROOT,
    WATCH_POLL_S,
    XVFB_SCREEN,
)
from scripts.electron_dev_launch import (  # noqa: F401
    LaunchPlan,
    backend_reuse_refusal,
    library_mode_for,
    needs_virtual_display,
    plan_launch,
    state_dir_for,
    with_ports,
)
from scripts.electron_dev_services import (  # noqa: F401
    _BackendProbe,
    _answers,
    _health_db,
    _listener_cwds,
    _port_free,
    _refuse_unless_ours,
    backend_stall,
    checkout_root,
    dead_service,
    ownership_mismatch,
    reuse_mismatch,
)
from scripts.electron_dev_timings import TimingsLog
from scripts.electron_dev_shell import (  # noqa: F401
    ShellBuild,
    ShellRegistrar,
    _build_shell,
    _watch_shell,
    child_env,
    shell_build_argv,
    shell_registration_dir,
    shell_sources_stamp,
    window_exit_status,
    write_shell_registration,
)
from scripts.electron_dev_launch import (  # noqa: F401
    _backend_env,
    _fixture_data_dir,
)
from scripts.electron_dev_services import (  # noqa: F401
    _backend_state_db,
    _expected_state_db,
    _wait_for,
)
from scripts.electron_dev_services import (  # noqa: F401
    _find,
    _electron_binary,
    _health_db,
    _resolve,
)
from scripts.electron_dev_process import (  # noqa: F401
    PIN_STOP_TIMEOUT_S,
    STOP_GRACE_S,
    _CLEANUP_FAILURES,
    _GROUPS,
    _REMEMBERED,
    _SPAWNED_AT,
    _cleanup_failed,
    _group_alive,
    _leader_is_ours,
    _live_tree,
    _running,
    _signal,
    _signal_pinned,
    _run_setup,
    _spawn,
    _stop,
    _stop_orphans,
    _stopped_within,
    _stops_deferred,
    _tracked,
    _tree,
    _wait_gone,
    exit_status,
    orphans_of,
    reap_exited,
    remember_tree,
    survivors_message,
)


def _rebind_moved_functions() -> None:
    """Make moved functions look up names on this module.

    Patching scripts.electron_dev.NAME then affects the moved code, not
    only the re-export binding on this module.
    """

    from scripts import electron_dev_process, electron_dev_services, electron_dev_shell

    # Rebound callables resolve names on this module so tests patch scripts.electron_dev only.
    _skip_process = frozenset({"_stops_deferred"})
    _shell_only = frozenset({"_build_shell", "_watch_shell"})
    _services_only = frozenset({"_find", "_resolve"})
    for mod in (electron_dev_process, electron_dev_shell, electron_dev_services):
        for name, obj in vars(mod).items():
            if mod is electron_dev_process and name in _skip_process:
                continue
            if mod is electron_dev_shell and name not in _shell_only:
                continue
            if mod is electron_dev_services and name not in _services_only:
                continue
            if isinstance(obj, types.FunctionType) and obj.__module__ == mod.__name__:
                rebound = types.FunctionType(
                    obj.__code__,
                    globals(),
                    obj.__name__,
                    obj.__defaults__,
                    obj.__closure__,
                )
                rebound.__module__ = __name__
                rebound.__doc__ = obj.__doc__
                rebound.__qualname__ = obj.__qualname__
                rebound.__annotations__ = obj.__annotations__
                rebound.__kwdefaults__ = obj.__kwdefaults__
                rebound.__dict__.update(obj.__dict__)
                globals()[name] = rebound
                setattr(mod, name, rebound)


_rebind_moved_functions()
del _rebind_moved_functions


def _time_window_load(cdp: str, timings: TimingsLog, timings_path: Path | None) -> None:
    """With --timings, block until the window's page fires `Page.loadEventFired`, then record `window_loaded`."""
    if timings_path is None:
        return
    from scripts.perf.cdp_wait import page_ws_url, wait_for_event

    try:
        ws_url = page_ws_url(cdp)
    except LookupError as exc:
        raise SystemExit(
            f"[ERROR] --timings: {exc}; the window's CDP port (OPENDJ_REMOTE_DEBUGGING_PORT) lists no page to time"
        ) from exc
    wait_for_event(ws_url, "Page.loadEventFired", READY_TIMEOUT_S)
    timings.event("window_loaded")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.electron_dev", description=__doc__.split("\n")[0])
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--data-dir", type=Path, help="library data dir for the backend (default: as webui-backend)")
    source.add_argument("--fixture", action="store_true", help="a throwaway two-track fixture library")
    parser.add_argument("--no-watch", action="store_true", help="do not rebuild and relaunch on shell edits")
    parser.add_argument("--timings", type=Path, help="append startup and rebuild timings to this JSON-lines file")
    args = parser.parse_args(argv)
    timings = TimingsLog(args.timings)

    from apps.webui.port_config import claim_ports

    ports = claim_ports()
    backend_origin = f"http://127.0.0.1:{ports.backend}"
    vite_origin = f"http://127.0.0.1:{ports.frontend}"
    pnpm = _resolve("pnpm")
    started: list[tuple[subprocess.Popen[bytes], str]] = []
    # Every child this run starts, service or setup step, gets the claimed pair.
    claimed = with_ports(dict(os.environ), backend=ports.backend, frontend=ports.frontend)

    # Refuse before building the fixture: the builder reseeds its library, and
    # a backend already up may be serving that very library (R-5).
    backend_up = _answers(f"{backend_origin}/api/v1/health")
    refusal = backend_reuse_refusal(
        backend_up=backend_up, explicit_source=args.fixture or args.data_dir is not None, origin=backend_origin
    )
    if refusal is not None:
        raise SystemExit(refusal)

    backend_env = _backend_env(args, backend_port=ports.backend, frontend_port=ports.frontend, backend_up=backend_up)

    # One slot, so the cleanup below stops whichever window a relaunch left running.
    windows: list[subprocess.Popen[bytes]] = []
    registrar = ShellRegistrar(None)
    try:
        if backend_up:
            _refuse_unless_ours("backend", backend_origin, _expected_state_db(), ports.backend)
            print(f"[OK] reusing the backend already on {backend_origin}", flush=True)
        else:
            backend = _spawn(
                [sys.executable, "-m", "apps.webui.server", "--port", str(ports.backend), "--reload"],
                cwd=REPO_ROOT,
                env=backend_env,
                service="backend",
                register=lambda process: started.append((process, "backend")),
            )
            _wait_for(f"{backend_origin}/api/v1/health", "backend", backend)
            print(f"[OK] backend (reloading) on {backend_origin}", flush=True)
        timings.event("backend_healthy")
        # The backend is ours from here (started, or verified above), so the window may register with it.
        registrar = ShellRegistrar(shell_registration_dir(_health_db(backend_origin)))

        if _answers(vite_origin):
            # Through Vite's /api proxy: it must reach the backend this run uses.
            _refuse_unless_ours("Vite server", vite_origin, _backend_state_db(backend_origin), ports.frontend)
            print(f"[OK] reusing the Vite server already on {vite_origin}", flush=True)
        else:
            vite = _spawn(
                [pnpm, "exec", "vite", "dev", "--host", "127.0.0.1"],
                cwd=FRONTEND_DIR,
                env=claimed,
                service="vite",
                register=lambda process: started.append((process, "vite")),
            )
            _wait_for(vite_origin, "vite", vite)
            print(f"[OK] Vite (HMR) on {vite_origin}", flush=True)
        timings.event("vite_ready")

        build = shell_build_argv(pnpm)
        stamp = shell_sources_stamp(ELECTRON_DIR / "src")
        if not _build_shell(build, ELECTRON_DIR, claimed):
            return 1
        timings.event("shell_built")
        from apps.shared.user_identity import running_as_root

        is_root = running_as_root()
        plan = plan_launch(
            electron_binary=_electron_binary(),
            backend_port=ports.backend,
            frontend_port=ports.frontend,
            environ=dict(os.environ),
            platform=sys.platform,
            is_root=is_root,
            xvfb_run=_find("xvfb-run"),  # plan_launch owns the missing-xvfb error
        )
        if not _port_free(plan.cdp_port):
            raise SystemExit(
                f"[ERROR] CDP port {plan.cdp_port} is taken: is another electron-dev running in this worktree?"
            )
        plan.state_dir.mkdir(parents=True, exist_ok=True)
        window = _spawn(plan.argv, env=plan.env, service="electron", register=windows.append)
        cdp = f"http://127.0.0.1:{plan.cdp_port}"
        _wait_for(f"{cdp}/json/version", "Electron", window)
        _time_window_load(cdp, timings, args.timings)
        registrar.record(window.pid)
        print(
            "\n[OK] Electron is up. Edit the web UI and it hot-reloads; edit apps/desktop/electron/src and it relaunches.\n"
            f"  window origin  {vite_origin}  (backend {backend_origin})\n"
            f"  CDP            {cdp}\n"
            f"  profile        {plan.state_dir}\n"
            "  drive it       claude mcp add opendj-electron "
            f"-e MDT_WEBVIEW_MCP_CDP={cdp} -e MDT_WEBVIEW_MCP_APP={vite_origin} -e MDT_WEBVIEW_MCP_ENGINE={backend_origin} "
            "-- pnpm --dir apps/desktop exec tsx mcp/webview-mcp.ts\n"
            f"  or             chrome-devtools-mcp --browser-url={cdp}\n",
            flush=True,
        )

        return _watch_shell(
            windows,
            plan,
            cdp=cdp,
            shell=ShellBuild(build, ELECTRON_DIR, stamp, claimed),
            no_watch=args.no_watch,
            started=started,
            # Only a backend this run started: a reused one is not ours to stop.
            backend_health=None if backend_up else f"{backend_origin}/api/v1/health",
            registrar=registrar,
            timings=timings,
        )
    except KeyboardInterrupt:
        return 0
    finally:
        # A second Ctrl+C, or `just` forwarding the same SIGTERM, must not cut
        # the cleanup short and orphan Vite or the backend (seen Wed 7 Oct 2026).
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, signal.SIG_IGN)
        for window in windows:
            _stop(window, "Electron")
        registrar.clear()
        for process, what in reversed(started):
            _stop(process, what)


class Terminated(BaseException):
    """SIGTERM, raised where the run is so its cleanup still runs.

    Not a KeyboardInterrupt: Ctrl+C is the user ending a dev session and exits 0,
    while SIGTERM comes from a CI timeout or a service manager, and must not read
    as a successful run.
    """


def _terminate(*_: object) -> None:
    raise Terminated


def run(body: Callable[[], int]) -> int:
    """Run ``body`` with SIGTERM as a stop that cleans up and exits 143 (128 + SIGTERM)."""
    signal.signal(signal.SIGTERM, _terminate)
    try:
        status = body()
    except Terminated:
        status = 128 + signal.SIGTERM
    return exit_status(status, _CLEANUP_FAILURES)


if __name__ == "__main__":
    raise SystemExit(run(main))
