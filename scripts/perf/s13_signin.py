"""Headed Google sign-in helper that writes a Playwright storageState for S13 capture.

Operator convention for ``--out`` (not a default): ``~/.local/state/af-perf-kpi/google-storage-state.json``.
Follow-on capture: ``just perf-capture --engine <url> --scenario S13 --google-storage-state <path>``.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

_REPO = Path(__file__).resolve().parents[2]
_FRONTEND_ROOT = _REPO / "apps" / "webui" / "frontend"
_BROWSER_SCRIPT = _REPO / "scripts" / "perf" / "s13_signin_browser.mjs"
_REQUEST_ORDER_SCRIPT = _REPO / "scripts" / "perf" / "boot_request_order.mjs"

_DOCUMENTED_OUT = "~/.local/state/af-perf-kpi/google-storage-state.json"
_OAUTH_ENV_NAMES = (
    "OPENDJ_GOOGLE_OAUTH_CLIENT_ID",
    "OPENDJ_GOOGLE_OAUTH_CLIENT_SECRET",
)
LAUNCH_MARGIN_S = 60
TIMEOUT_EXIT_CODE = 124


def _http_json(method: str, url: str) -> tuple[int, Any]:
    request = Request(url, headers={"Accept": "application/json"}, method=method)
    try:
        with urlopen(request, timeout=10) as response:
            raw = response.read().decode("utf-8")
            payload = json.loads(raw) if raw else None
            return response.status, payload
    except HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            payload = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            payload = raw
        return exc.code, payload
    except URLError as exc:
        raise ConnectionError(str(exc.reason)) from exc


def probe_engine_health(frontend: str) -> str | None:
    """Return an error message, or None when GET /api/v1/health succeeds."""
    origin = frontend.rstrip("/")
    try:
        status, _payload = _http_json("GET", f"{origin}/api/v1/health")
    except ConnectionError as exc:
        return f"engine unreachable: {exc}"
    if status != 200:
        return f"engine health returned HTTP {status}"
    return None


def record_request_order(frontend: str, log_path: Path) -> int:
    """Write PERF-UI-03 request-order JSON; exit non-zero if library GETs are late."""
    from datetime import UTC, datetime

    origin = frontend.rstrip("/")
    reason = probe_engine_health(origin)
    if reason is not None:
        print(reason, file=sys.stderr)
        return 1
    engine_resolved_at = datetime.now(UTC).isoformat()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            "pnpm",
            "exec",
            "node",
            str(_REQUEST_ORDER_SCRIPT),
            "--frontend",
            origin,
            "--out",
            str(log_path),
            "--engine-resolved-at",
            engine_resolved_at,
        ],
        cwd=_FRONTEND_ROOT,
        env=os.environ.copy(),
    )
    return proc.returncode


def preflight(frontend: str) -> str | None:
    """Return an error message, or None when the engine is reachable and OAuth is configured."""
    origin = frontend.rstrip("/")
    try:
        status, payload = _http_json("GET", f"{origin}/api/v1/health")
    except ConnectionError as exc:
        return f"engine unreachable: {exc}"
    if status != 200:
        return f"engine health returned HTTP {status}"
    configured = isinstance(payload, dict) and payload.get("google_oauth_configured") is True
    if not configured:
        return f"Google OAuth is not configured; set {_OAUTH_ENV_NAMES[0]} and {_OAUTH_ENV_NAMES[1]}"
    return None


def _browser_command(*, frontend: str, out: Path, timeout_s: int) -> list[str]:
    return [
        "pnpm",
        "exec",
        "node",
        str(_BROWSER_SCRIPT),
        "--frontend",
        frontend,
        "--out",
        str(out),
        "--timeout-s",
        str(timeout_s),
    ]


def _kill_process_group(proc: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()


def _run_bounded(command: list[str], *, cwd: Path, limit_s: float) -> int:
    """Run command in its own process group; kill the whole group and return 124 past limit_s."""
    proc = subprocess.Popen(command, cwd=cwd, env=os.environ.copy(), start_new_session=True)
    try:
        return proc.wait(timeout=limit_s)
    except subprocess.TimeoutExpired:
        _kill_process_group(proc)
        print(
            f"browser helper still running after {limit_s:g}s; killed its process group",
            file=sys.stderr,
        )
        return TIMEOUT_EXIT_CODE
    except BaseException:
        _kill_process_group(proc)
        raise


def launch_browser(*, frontend: str, out: Path, timeout_s: int) -> int:
    """Run the Node Playwright helper, bounded to timeout_s + LAUNCH_MARGIN_S.

    Returns the helper's exit code, or 124 when its process group had to be killed.
    """
    command = _browser_command(frontend=frontend, out=out, timeout_s=timeout_s)
    return _run_bounded(command, cwd=_FRONTEND_ROOT, limit_s=timeout_s + LAUNCH_MARGIN_S)


def finalize_storage_state(out: Path) -> int:
    """Set mode 600 and print path plus cookie/origin counts (never values)."""
    os.chmod(out, 0o600)
    payload = json.loads(out.read_text(encoding="utf-8"))
    cookies = payload.get("cookies")
    origins = payload.get("origins")
    cookie_count = len(cookies) if isinstance(cookies, list) else 0
    origin_count = len(origins) if isinstance(origins, list) else 0
    print(f"saved {out} ({cookie_count} cookies, {origin_count} origins)")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Open headed Chromium at the openDJ login page and save a Playwright storageState for S13 KPI capture."
        ),
    )
    parser.add_argument(
        "--frontend",
        required=True,
        help=(
            "SPA or engine origin (for example http://127.0.0.1:8686). "
            "Probes {origin}/api/v1/health before opening a browser."
        ),
    )
    parser.add_argument(
        "--out",
        help=(f"Destination path for the Playwright storageState JSON. Operator convention: {_DOCUMENTED_OUT}"),
    )
    parser.add_argument(
        "--request-order-log",
        metavar="PATH",
        help=(
            "Optional PERF-UI-03 diagnostics: write boot request-order JSON and "
            "exit non-zero when ui-prefs or tracks GET starts after BrandLaunch "
            "first frame."
        ),
    )
    parser.add_argument(
        "--timeout-s",
        type=int,
        default=600,
        help="Bounded wait for an authenticated session after the window opens (default: 600).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    frontend = args.frontend.rstrip("/")
    if args.request_order_log:
        return record_request_order(frontend, Path(args.request_order_log).expanduser())
    if not args.out:
        parser.error("--out is required unless --request-order-log is set")
    out = Path(args.out).expanduser()

    reason = preflight(frontend)
    if reason is not None:
        print(reason, file=sys.stderr)
        return 1

    out.parent.mkdir(parents=True, exist_ok=True)
    staging = out.parent / f".{out.name}.staging-{os.getpid()}"
    print("Sign in with Google in the opened window.")
    browser_code = launch_browser(frontend=frontend, out=staging, timeout_s=args.timeout_s)
    if browser_code != 0:
        staging.unlink(missing_ok=True)
        return 1
    if not staging.is_file():
        print("browser helper exited without writing storageState", file=sys.stderr)
        staging.unlink(missing_ok=True)
        return 1
    staging.replace(out)
    return finalize_storage_state(out)


if __name__ == "__main__":
    raise SystemExit(main())
