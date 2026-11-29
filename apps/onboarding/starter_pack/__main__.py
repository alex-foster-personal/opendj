"""``python -m apps.onboarding.starter_pack``: build, status, install (ONBOARD-17120).

    build    --tracks DIR --licence licence.json --out DIR [--backend B ...] [--scratch DIR] [--no-analyse]
    status   [--manifest-url URL] [--data-dir DIR]     what would install, and is it installed
    install  [--manifest-url URL] --data-dir DIR       the same install the onboarding button runs

``install`` here runs in-process against a data dir and is for agents and
tests; against a running app use ``opendj starter-pack install`` (HTTP job) so
the engine owns the writes. Every answer is one JSON object on stdout; a
refusal is ``{"error": code, "message": ...}`` with exit 1.

-Claude
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from apps.onboarding.starter_pack.config import load_config
from apps.onboarding.starter_pack.manifest import StarterPackError


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m apps.onboarding.starter_pack")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build", help="analyse a folder of licensed tracks and write a pack")
    build.add_argument("--tracks", type=Path, required=True)
    build.add_argument("--licence", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)
    build.add_argument("--backend", action="append", default=None, help="repeatable; default: first-import lanes")
    build.add_argument("--scratch", type=Path, default=None, help="keep the analysis data dir here for rebuilds")
    build.add_argument("--no-analyse", dest="analyse", action="store_false")
    for name in ("status", "install"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--manifest-url", default=None)
        cmd.add_argument("--data-dir", type=Path, required=name == "install")
    return parser


def _print(payload: dict[str, object]) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "build":
            from apps.onboarding.starter_pack.build import DEFAULT_BACKENDS, build_pack

            manifest = build_pack(
                tracks_dir=args.tracks,
                licence_path=args.licence,
                out_dir=args.out,
                backends=tuple(args.backend) if args.backend else DEFAULT_BACKENDS,
                scratch=args.scratch,
                analyse=args.analyse,
            )
            _print({"manifest": str(manifest)})
            return 0
        from apps.onboarding.starter_pack.status import starter_pack_status

        url = args.manifest_url or load_config().manifest_url
        if args.command == "status":
            _print(starter_pack_status(data_dir=args.data_dir, manifest_url=url))
            return 0
        if args.command == "install":
            from apps.onboarding.starter_pack.install import install_starter_pack

            data_dir = args.data_dir.resolve()

            def emit(progress: float, message: str) -> None:
                print(f"[{progress:6.1%}] {message}", file=sys.stderr)

            _print(install_starter_pack(data_dir=data_dir, manifest_url=url, emit=emit).to_dict())
            return 0
        raise AssertionError(f"unhandled command {args.command!r}")
    except StarterPackError as exc:
        _print({"error": exc.code, "message": str(exc)})
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
