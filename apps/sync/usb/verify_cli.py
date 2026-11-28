"""CLI entrypoints for ``python -m apps.sync.usb.verify``."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from rich.console import Console
from rich.table import Table

from apps.sync.usb import profile as profile_mod
from apps.sync.usb.diff import compute_plan
from apps.sync.usb.preflight import ALL_CHECKS, preflight
from apps.sync.usb.verify_engine import report_to_jsonable, verify_drive
from apps.sync.usb.verify_types import FileStatus

console = Console(width=120)


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m apps.sync.usb.verify",
        description="Verify drive contents against canonical (SHA-256).",
    )
    p.add_argument("--profile", required=False, default=None)
    p.add_argument(
        "--pioneer-export",
        dest="pioneer_export",
        default=None,
        help="Rekordbox-exported Pioneer tree (USB root or PIONEER/ dir)",
    )
    p.add_argument(
        "--expected",
        default=None,
        help="Optional JSON of expected stick values (Pioneer export mode)",
    )
    p.add_argument(
        "--drive-root",
        default=None,
        help="Drive mount path (defaults from the profile label on macOS; required elsewhere)",
    )
    p.add_argument("--json", dest="json_out", default=None)
    p.add_argument("--only-drift", action="store_true")
    p.add_argument("--skip-playlists", action="store_true")
    p.add_argument("--no-detect-renames", action="store_true")
    p.add_argument(
        "--from-shared-state",
        action="store_true",
    )
    p.add_argument(
        "--skip-check",
        action="append",
        default=[],
        choices=list(ALL_CHECKS),
    )
    p.add_argument("--verbose", action="store_true")
    return p


def _main_pioneer_export(args: argparse.Namespace) -> int:
    from apps.sync.usb.pioneer.value_verify import (
        load_expected_json,
        pioneer_export_exit_code,
        stick_values_to_jsonable,
        verify_stick_values,
    )

    pioneer_path = Path(args.pioneer_export)
    if not pioneer_path.exists():
        console.print(f"[red]path not found: {pioneer_path}[/red]")
        return 2

    expected = None
    if args.expected:
        expected = load_expected_json(Path(args.expected))

    try:
        report = verify_stick_values(pioneer_path, expected=expected)
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        return 2

    if not report.is_rekordbox_export:
        console.print(f"[yellow]{report.overlay_note}[/yellow]")
        if args.json_out:
            Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.json_out).write_text(
                json.dumps(stick_values_to_jsonable(report), indent=2, sort_keys=True),
                encoding="utf-8",
            )
        return 4

    console.print(f"tracks on stick: {report.tracks_on_stick}")
    console.print(f"({report.denominator_label})")

    table = Table(title="stick values")
    table.add_column("field")
    for col in ("present", "absent", "match", "mismatch", "unread"):
        table.add_column(col, justify="right")
    for label, counts in (
        ("key", report.key),
        ("loudness", report.loudness),
        ("grid", report.grid),
    ):
        table.add_row(
            label,
            str(counts.present),
            str(counts.absent),
            str(counts.match),
            str(counts.mismatch),
            str(counts.unread),
        )
    console.print(table)

    if report.unread_reasons:
        for reason in report.unread_reasons:
            console.print(f"[dim]unread: {reason}[/dim]")

    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(
            json.dumps(stick_values_to_jsonable(report), indent=2, sort_keys=True),
            encoding="utf-8",
        )
        console.print(f"[green]wrote {args.json_out}[/green]")

    return pioneer_export_exit_code(report, has_expected=expected is not None)


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.pioneer_export:
        return _main_pioneer_export(args)
    if not args.profile:
        _build_parser().error("--profile is required when --pioneer-export is not set")
    try:
        profile = profile_mod.load(args.profile)
        drive_root = Path(args.drive_root) if args.drive_root else profile.mount_point
    except FileNotFoundError as exc:
        console.print(f"[red]profile not found: {exc}[/red]")
        return 2
    except profile_mod.ProfileError as exc:
        console.print(f"[red]profile error: {exc}[/red]")
        return 2

    # Load through the facade so tests can monkeypatch apps.sync.usb.verify.load_canonical_tracks.
    from apps.sync.usb import verify as verify_mod

    canonical = verify_mod.load_canonical_tracks(
        playlist_names=profile.playlists,
        use_shared_state=args.from_shared_state,
    )

    # Preflight without write_probe (verify is read-only).
    plan = compute_plan(profile=profile, canonical=canonical, drive_root=drive_root)
    pre = preflight(
        profile,
        plan,
        drive_root=drive_root,
        write_probe=False,
        skip_checks=set(args.skip_check),
    )
    if not pre.ok:
        for err in pre.errors:
            console.print(f"[red]preflight:[/red] {err}")
        return 3

    report = verify_drive(
        profile=profile,
        canonical=canonical,
        drive_root=drive_root,
        skip_playlists=args.skip_playlists,
        detect_renames=not args.no_detect_renames,
    )

    summary = Table(title=f"verify: {profile.name}")
    summary.add_column("status")
    summary.add_column("count", justify="right")
    summary.add_row("ok", str(report.ok))
    summary.add_row("missing", str(report.missing))
    summary.add_row("extra", str(report.extra))
    summary.add_row("corrupted", str(report.corrupted))
    summary.add_row("renamed", str(report.renamed))
    summary.add_row("playlists_ok", str(report.playlists_ok))
    summary.add_row("playlists_broken", str(len(report.playlists_broken)))
    console.print(summary)
    console.print(f"[dim]hashed in {report.duration_seconds}s[/dim]")

    if args.verbose or args.only_drift:
        table = Table(title="per-file")
        table.add_column("status")
        table.add_column("expected")
        table.add_column("actual")
        for f in report.files:
            if args.only_drift and f.status is FileStatus.OK:
                continue
            table.add_row(f.status.value, f.expected_path or "", f.actual_path or "")
        console.print(table)

    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(
            json.dumps(report_to_jsonable(report), indent=2, sort_keys=True),
            encoding="utf-8",
        )
        console.print(f"[green]wrote {args.json_out}[/green]")

    drift = report.drift_count() + len(report.playlists_broken)
    return 0 if drift == 0 else 5
