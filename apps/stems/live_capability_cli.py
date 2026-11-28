"""Read installed capability or report the composed live-stems envelope as JSON."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from apps.shared.perf_tier import HostInfoUnavailable, resolve_tier
from apps.stems.live_capability import (
    LiveStemsCapabilityError,
    compose_live_stems_plan,
    load_capability,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m apps.stems.live_capability",
        description="read installed live-stems capability or its composed envelope plan",
    )
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--deck-count", type=int)
    parser.add_argument("--bpm", type=float, default=120.0)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    status = 0
    try:
        capability = load_capability(args.data_dir)
        body = capability.to_dict()
        if args.deck_count is not None:
            decision = compose_live_stems_plan(
                capability,
                resolved_tier=resolve_tier(data_dir=args.data_dir),
                deck_count=args.deck_count,
                bpm=args.bpm,
            )
            body.update(decision.to_dict())
            if not decision.enabled:
                print(f"error: {decision.reason}", file=sys.stderr)
                status = 2
    except (LiveStemsCapabilityError, HostInfoUnavailable) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(body, indent=2, sort_keys=True, allow_nan=False))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
