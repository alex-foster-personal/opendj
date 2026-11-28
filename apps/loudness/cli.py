"""CLI for apps.loudness: scan one or more audio files for EBU R128 loudness.

    python -m apps.loudness scan TRACK [TRACK ...] [--target-lufs -14] [--json]

Exit codes: 0 all files scanned, 1 any file failed. A failure prints the reason
and does not stop the remaining files, so a batch reports every problem in one
run rather than one per invocation.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import TypedDict

from apps.loudness.scan import (
    DEFAULT_CEILING_DBTP,
    DEFAULT_TARGET_LUFS,
    LoudnessError,
    scan_file,
)

# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------

_HUMAN_LABEL_WIDTH = 13
_HUMAN_VALUE_WIDTH = 8
_CLAMPED_BY_PEAK_SUFFIX = " (clamped by peak ceiling)"

_HUMAN_ROWS: tuple[tuple[str, str, str], ...] = (
    ("integrated", "integrated_lufs", "LUFS"),
    ("range", "loudness_range_lu", "LU"),
    ("true peak", "true_peak_dbtp", "dBTP"),
    ("gain", "gain_db", "dB"),
)


class _HumanRenderPayload(TypedDict):
    integrated_lufs: float
    loudness_range_lu: float
    true_peak_dbtp: float
    gain_db: float
    gain_clamped: bool


def _render_human(path: Path, scan_json: _HumanRenderPayload) -> str:
    numeric_by_key = {
        "integrated_lufs": scan_json["integrated_lufs"],
        "loudness_range_lu": scan_json["loudness_range_lu"],
        "true_peak_dbtp": scan_json["true_peak_dbtp"],
        "gain_db": scan_json["gain_db"],
    }
    lines = [path.name]
    for label, key, unit in _HUMAN_ROWS:
        suffix = _CLAMPED_BY_PEAK_SUFFIX if key == "gain_db" and scan_json["gain_clamped"] else ""
        value = numeric_by_key[key]
        lines.append(f"  {label:<{_HUMAN_LABEL_WIDTH}}{value:>{_HUMAN_VALUE_WIDTH}} {unit}{suffix}")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# entry
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Construct the ``python -m apps.loudness`` argument parser."""
    parser = argparse.ArgumentParser(prog="python -m apps.loudness")
    sub = parser.add_subparsers(dest="command", required=True)
    scan_cmd = sub.add_parser("scan", help="measure EBU R128 loudness for files")
    scan_cmd.add_argument("tracks", nargs="+", type=Path)
    scan_cmd.add_argument(
        "--target-lufs",
        type=float,
        default=DEFAULT_TARGET_LUFS,
        help=f"loudness target for the derived gain (default {DEFAULT_TARGET_LUFS})",
    )
    scan_cmd.add_argument(
        "--ceiling-dbtp",
        type=float,
        default=DEFAULT_CEILING_DBTP,
        help=f"true-peak ceiling the gain may not breach (default {DEFAULT_CEILING_DBTP})",
    )
    scan_cmd.add_argument("--json", action="store_true", help="emit JSON lines")
    return parser


def run_scan_command(args: argparse.Namespace) -> int:
    """Execute a parsed ``scan`` subcommand. Returns the process exit code."""
    failed = False
    for track in args.tracks:
        try:
            payload = scan_file(track).report_payload(
                target_lufs=args.target_lufs,
                ceiling_dbtp=args.ceiling_dbtp,
            )
        except LoudnessError as exc:
            print(f"[ERROR] {track}: {exc}", file=sys.stderr)
            failed = True
            continue
        if args.json:
            print(json.dumps(payload))
        else:
            print(_render_human(track, payload))
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "scan":
        return run_scan_command(args)
    raise AssertionError(f"unhandled command {args.command!r}")
