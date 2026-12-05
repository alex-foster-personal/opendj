"""``python -m apps.engine_core serve --data-dir PATH --port N [--host H] [--machine-name NAME]``.

argparse rather than typer: typer is not in the repo venv, and a CLI that
needs a new dependency to print its own help is not a chassis.

Ordering here is the whole point of the CLI entry. The env contract is applied
BEFORE the first ``apps.webui`` import, because the legacy modules resolve
their paths at import time; importing them first would bind them to the
wrong data dir with no error anywhere. The engine lock is taken before the
app is built, so a second engine refuses early instead of after the socket
is bound. The serve path that enforces this lives in ``apps.engine_core.boot``.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from apps.engine_core import boot
from apps.engine_core.config import (
    ENGINE_VERSION,
    EngineBootError,
    build_config,
)
from apps.feature_flags.profiles import (
    BUILD_PROFILE_ENV,
    UnknownProfileError,
    available_profiles,
    profile_path,
)

EXIT_OK: int = 0
#: Seconds uvicorn waits for open requests once the engine is quitting
#: (W43). Shorter than the dev webui daemon's shared ``GRACEFUL_SHUTDOWN_S``
#: (apps/shared/uvicorn_shutdown.py): a quit must end inside
#: ``QUIT_DEADLINE_S``, and the long polls that used to hold this window are
#: now released before it starts, so what is left is an ordinary request.
GRACEFUL_SHUTDOWN_S: int = 1
EXIT_LOCKED: int = 1
EXIT_REFUSED: int = 2
# Keep the CLI contract stable while the serve implementation lives in boot.
EXIT_STARTUP_FAILED: int = boot.EXIT_STARTUP_FAILED
HUB_MACHINE_NAME_ENV: str = "MDT_HUB_MACHINE_NAME"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m apps.engine_core",
        description=f"opendj engine {ENGINE_VERSION}",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the engine")
    serve.add_argument(
        "--data-dir", required=True, help="absolute path to the library data dir"
    )
    serve.add_argument("--port", required=True, type=int)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument(
        "--workers",
        type=int,
        default=1,
        help="single-worker by design; anything else is refused",
    )
    serve.add_argument("--log-level", default="info")
    serve.add_argument(
        "--build-profile",
        default=None,
        help=(
            "named feature-flag profile for this boot, e.g. 'appstore'. "
            f"One of: {', '.join(available_profiles())}. Sets "
            f"{BUILD_PROFILE_ENV} for the process; an explicit "
            "MDT_FEATURE_FLAGS_FILE still wins. An unknown name is refused, "
            "never defaulted to the full build."
        ),
    )
    serve.add_argument(
        "--machine-name",
        default=os.environ.get(HUB_MACHINE_NAME_ENV),
        help=(
            "this hub's CloudSync display/registration name "
            f"(default: ${HUB_MACHINE_NAME_ENV} when set, otherwise the "
            "short hostname at first sync)"
        ),
    )
    rescue = sub.add_parser("rescue", help="list or restore Gig performance snapshots")
    rescue_sub = rescue.add_subparsers(dest="rescue_command", required=True)
    rescue_list = rescue_sub.add_parser("list", help="GET /api/v1/rescue/snapshots")
    rescue_list.add_argument("--data-dir", required=True)
    rescue_list.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("MUSIC_DJ_BACKEND_PORT", "8585")),
    )
    rescue_list.add_argument("--json", action="store_true")
    rescue_restore = rescue_sub.add_parser(
        "restore", help="POST /api/v1/rescue/restore"
    )
    rescue_restore.add_argument("--data-dir", required=True)
    rescue_restore.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("MUSIC_DJ_BACKEND_PORT", "8585")),
    )
    rescue_restore.add_argument("--play", action="store_true")
    rescue_restore.add_argument("--snapshot-id")
    rescue_restore.add_argument("--json", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "rescue":
        from apps.engine_core.rescue_cli import run_rescue

        rescue_argv = [args.rescue_command]
        rescue_argv.extend(["--data-dir", args.data_dir])
        rescue_argv.extend(["--port", str(args.port)])
        if getattr(args, "json", False):
            rescue_argv.append("--json")
        if getattr(args, "play", False):
            rescue_argv.append("--play")
        snapshot_id = getattr(args, "snapshot_id", None)
        if snapshot_id:
            rescue_argv.extend(["--snapshot-id", snapshot_id])
        return run_rescue(rescue_argv)
    try:
        _apply_build_profile(args.build_profile)
        cfg = build_config(args.data_dir, args.host, args.port)
        boot.preflight(cfg, workers=args.workers)
    except EngineBootError as exc:
        print(f"[ERROR] engine refused to boot: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    return boot.serve(cfg, log_level=args.log_level, machine_name=args.machine_name)


def _apply_build_profile(name: str | None) -> None:
    """Publish ``--build-profile`` to the environment, validating it first.

    Set as an env var rather than threaded through EngineConfig because the
    flag store is read at import-adjacent startup by ``create_app`` and by any
    subprocess this boot spawns, and one env var reaches all of them. Validated
    HERE so a typo dies at argument parsing with the list of real profiles,
    rather than at flag-load time inside the app factory.
    """
    if name is None:
        return
    try:
        profile_path(name)
    except UnknownProfileError as exc:
        raise EngineBootError(str(exc)) from exc
    os.environ[BUILD_PROFILE_ENV] = name


if __name__ == "__main__":
    raise SystemExit(main())
