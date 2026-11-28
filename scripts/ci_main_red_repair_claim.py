"""Claim-before-repair lock for main-red trunk work (10xHunter X26).

Several agents opened parallel PRs for the same failing identity. One owner
holds the repair lock per main head and identity set until release or lease expiry.

Coordination:
- Host-local file + lock under ``OPENDJ_CI_WATCH_DIR`` (default: the same tree as
  ``scripts.ci_main_red`` uses for ``main-red.json``).
- Cross-host: when ``gh`` can reach GitHub, claim/release also posts to the open
  ``ci:trunk-red`` issue (override with ``OPENDJ_MAIN_RED_REPAIR_ISSUE``), matching
  the job-boards anti-collision surface documented in ``private-path-redacted``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from scripts.ci_main_red_repair_claim_config import (
    EXIT_ERROR,
    EXIT_HELD,
    EXIT_PRECONDITION,
    GITHUB_CLAIM_MARKER,
    GITHUB_RELEASE_MARKER,
    LINE_PREFIX,
    MAIN_RED_CACHE,
    ClaimRecord,
    GithubCoordinationError,
    UnsupportedCoordModeError,
    claim_key,
    identities_key,
    reset_cli_claim_dir,
    set_cli_claim_dir,
    set_gh_runner,
)
from scripts.ci_main_red_repair_claim_file import claim_file_paths
from scripts.ci_main_red_repair_claim_github import (
    coord_mode,
    flatten_github_pages,
    parse_github_active_claims,
    parse_github_claim_thread,
    reset_gh_executable_cache,
)
from scripts.ci_main_red_repair_claim_ops import release, status, try_claim


def main(argv: list[str] | None = None) -> int:
    try:
        return _main_inner(argv)
    except (GithubCoordinationError, UnsupportedCoordModeError) as exc:
        print(f"{LINE_PREFIX} error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except Exception as exc:  # noqa: BLE001 -- CLI boundary: distinct code from EXIT_HELD
        print(f"{LINE_PREFIX} error: {exc}", file=sys.stderr)
        return EXIT_ERROR


def _main_inner(argv: list[str] | None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--claim-dir",
        type=Path,
        default=None,
        help="override OPENDJ_CI_WATCH_DIR for this invocation",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    try_p = sub.add_parser("try", help="claim the current main-red set for one owner")
    try_p.add_argument("--owner", required=True)
    try_p.add_argument("--takeover-note", default="")
    rel_p = sub.add_parser("release", help="release a claim held by owner")
    rel_p.add_argument("--owner", required=True)
    sub.add_parser("status", help="print the current claim and main-red summary")
    args = parser.parse_args(argv)
    set_cli_claim_dir(args.claim_dir)
    # Fail on invalid OPENDJ_MAIN_RED_REPAIR_COORD before main-red or GitHub I/O.
    coord_mode()

    if args.cmd == "try":
        ok, message = try_claim(args.owner, takeover_note=args.takeover_note, claim_dir=args.claim_dir)
        print(message)
        if not ok and "not red" in message:
            return EXIT_PRECONDITION
        return 0 if ok else EXIT_HELD
    if args.cmd == "release":
        ok, message = release(args.owner, claim_dir=args.claim_dir)
        print(message)
        return 0 if ok else EXIT_HELD
    print(status(claim_dir=args.claim_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "EXIT_ERROR",
    "EXIT_HELD",
    "EXIT_PRECONDITION",
    "GITHUB_CLAIM_MARKER",
    "GITHUB_RELEASE_MARKER",
    "MAIN_RED_CACHE",
    "ClaimRecord",
    "GithubCoordinationError",
    "UnsupportedCoordModeError",
    "claim_file_paths",
    "claim_key",
    "identities_key",
    "main",
    "parse_github_active_claims",
    "parse_github_claim_thread",
    "release",
    "reset_cli_claim_dir",
    "reset_gh_executable_cache",
    "set_gh_runner",
    "try_claim",
]
