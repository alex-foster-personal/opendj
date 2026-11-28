"""CLI entry points for relink and relink-undo."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from rich.console import Console
from rich.table import Table

from apps.reconcile import match
from apps.reconcile.index_disk import CACHE_PATH, DEFAULT_ROOTS, build_index
from apps.reconcile.relink_availability import measure_availability
from apps.reconcile.relink_log import log_path_for, read_log, write_log
from apps.reconcile.relink_select import reject_unsafe, select_entries
from apps.reconcile.relink_types import (
    APPLICABLE_BUCKETS,
    BUCKETS_NEEDING_RISK_FLAG,
    DEFAULT_MIN_CONFIDENCE,
    RelinkEntry,
    Rejection,
)
from apps.reconcile.relink_writer import apply_entries, backup_state_db
from apps.shared import paths
from apps.shared.state import db as state_db_mod

console = Console(width=120)


def _classify(args: argparse.Namespace) -> tuple[list[match.RowResult], list[str]]:
    """Load rows, index the disk, classify. Returns results + recorded paths."""
    state_db = args.data_dir / "state" / "state.db"
    if not state_db.exists():
        raise SystemExit(f"state DB not found at {state_db}")
    rb_db = args.data_dir / "master.plain.db"
    rows = match.load_track_rows(state_db, rb_db=rb_db if rb_db.exists() else None)
    console.print(f"  {len(rows)} track rows read (read-only)")
    cache = args.index_cache or args.data_dir / "state" / CACHE_PATH.name
    roots = args.roots if args.roots else list(DEFAULT_ROOTS)
    index, stats = build_index(roots, cache_path=cache, rebuild=args.rebuild_index)
    console.print(f"  {stats.walked} disk audio files indexed ({stats.tag_reads} tag reads, {stats.reused} cache hits)")
    results = match.classify_rows(rows, index)
    return results, [r.file_path for r in rows if r.file_path]


def _print_selection(entries: Sequence[RelinkEntry], rejected: Sequence[Rejection], head: int) -> None:
    table = Table(title=f"Selected relinks ({len(entries)})", show_lines=False)
    table.add_column("stable_id", style="bold")
    table.add_column("tier")
    table.add_column("conf", justify="right")
    table.add_column("old -> new")
    for entry in entries[:head]:
        table.add_row(
            entry.stable_id[:12],
            entry.tier,
            f"{entry.confidence:.3f}",
            f"[dim]{entry.old_path}[/dim]\n-> {entry.new_path}",
        )
    console.print(table)
    if len(entries) > head:
        console.print(f"[dim]... and {len(entries) - head} more[/dim]")
    if rejected:
        console.print(f"[yellow]{len(rejected)} row(s) rejected pre-write:[/yellow]")
        for rej in rejected[:10]:
            console.print(f"  x {rej.stable_id[:12]}: {rej.reason} ({rej.new_path})")
        if len(rejected) > 10:
            console.print(f"  ... and {len(rejected) - 10} more")


def cmd_relink(argv: list[str] | None = None) -> int:
    args = _relink_parser().parse_args(argv)
    live = bool(args.live)
    if live and not args.i_understand_the_risks:
        console.print("[red]--live requires --i-understand-the-risks.[/red] Nothing written.")
        return 2
    # ``action="append"`` cannot carry a mutable default, so the default lands
    # here rather than in the parser.
    buckets = list(args.bucket) if args.bucket else ["relinkable-auto"]
    risky = set(buckets) & BUCKETS_NEEDING_RISK_FLAG
    if risky and not args.i_understand_the_risks:
        console.print(
            f"[red]bucket(s) {sorted(risky)} need --i-understand-the-risks even "
            "for a dry run: they are the buckets a human is supposed to "
            "adjudicate.[/red]"
        )
        return 2

    state_db = args.data_dir / "state" / "state.db"
    console.print("[bold]Step 1:[/bold] classifying (read-only)")
    results, recorded = _classify(args)
    counts = match.bucket_counts(results)
    console.print("  " + "  ".join(f"{k}={v}" for k, v in counts.items()))

    console.print("[bold]Step 2:[/bold] selecting")
    try:
        entries = select_entries(
            results,
            buckets=buckets,
            min_confidence=args.min_confidence,
            limit=args.limit,
        )
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        return 2
    entries, rejected = reject_unsafe(entries, all_recorded_paths=recorded)
    _print_selection(entries, rejected, args.head)
    if not entries:
        console.print("[yellow]Nothing to apply.[/yellow]")
        return 1

    out_dir = args.out_dir or args.data_dir / "reconcile"
    log = write_log(entries, log_path_for(out_dir, live=live))
    console.print(f"[bold]Step 3:[/bold] reversal log written FIRST -> {log}")

    if not live:
        console.print(
            "[green]DRY RUN[/green] -- state.db untouched. Re-run with --live --i-understand-the-risks to apply."
        )
        return 0

    before = measure_availability(state_db)
    backup = backup_state_db(state_db, out_dir / "backups")
    console.print(f"[bold]Step 4:[/bold] state.db backed up -> {backup}")
    console.print(f"[bold]Step 5:[/bold] applying {len(entries)} row(s)")
    outcomes = apply_entries(state_db, entries, actor="reconcile.relink")
    changed = sum(1 for o in outcomes if o.outcome == "changed")
    already = sum(1 for o in outcomes if o.outcome == "already")
    after = measure_availability(state_db)

    summary = Table(title="Live relink summary", show_lines=False)
    summary.add_column("Metric", style="bold")
    summary.add_column("Value", justify="right")
    summary.add_row("Rows attempted", str(len(entries)))
    summary.add_row("Rows changed", str(changed))
    summary.add_row("Rows already at target", str(already))
    summary.add_row("Available BEFORE", f"{before.present} / {before.total}")
    summary.add_row("Available AFTER", f"{after.present} / {after.total}")
    summary.add_row("Delta", f"+{after.present - before.present}")
    summary.add_row("Reversal log", str(log))
    console.print(summary)
    console.print(
        f"[dim]Undo with: python -m apps.reconcile relink-undo --log {log} --live --i-understand-the-risks[/dim]"
    )
    return 0


def cmd_relink_undo(argv: list[str] | None = None) -> int:
    args = _undo_parser().parse_args(argv)
    if args.live and not args.i_understand_the_risks:
        console.print("[red]--live requires --i-understand-the-risks.[/red] Nothing written.")
        return 2
    state_db = args.data_dir / "state" / "state.db"
    if not state_db.exists():
        console.print(f"[red]state DB not found at {state_db}[/red]")
        return 2
    try:
        entries = read_log(args.log)
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]{exc}[/red]")
        return 2
    if args.limit is not None:
        entries = entries[: args.limit]
    console.print(f"[bold]{len(entries)}[/bold] row(s) in {args.log}")

    if not args.live:
        # Dry run still consults the DB so the preview is truthful about which
        # rows would revert, which are already reverted and which have drifted.
        conn = state_db_mod.open_ro(state_db)
        try:
            preview: dict[str, int] = {"revert": 0, "already": 0, "conflict": 0}
            for entry in entries:
                row = conn.execute(
                    "SELECT file_path FROM tracks WHERE stable_id = ? AND deleted_at IS NULL",
                    (entry.stable_id,),
                ).fetchone()
                if row is None:
                    preview["conflict"] += 1
                elif row[0] == entry.new_path:
                    preview["revert"] += 1
                elif row[0] == entry.old_path:
                    preview["already"] += 1
                else:
                    preview["conflict"] += 1
        finally:
            conn.close()
        console.print(
            f"[green]DRY RUN[/green] would revert {preview['revert']}, "
            f"skip {preview['already']} already-reverted, "
            f"report {preview['conflict']} conflict(s). state.db untouched."
        )
        return 0

    before = measure_availability(state_db)
    backup = backup_state_db(state_db, args.data_dir / "reconcile" / "backups")
    console.print(f"state.db backed up -> {backup}")
    outcomes = apply_entries(
        state_db,
        entries,
        reverse=True,
        tolerate_conflicts=True,
        actor="reconcile.relink-undo",
    )
    reverted = sum(1 for o in outcomes if o.outcome == "changed")
    already = sum(1 for o in outcomes if o.outcome == "already")
    conflicts = [o for o in outcomes if o.outcome == "conflict"]
    after = measure_availability(state_db)

    table = Table(title="Undo summary", show_lines=False)
    table.add_column("Metric", style="bold")
    table.add_column("Value", justify="right")
    table.add_row("Rows in log", str(len(entries)))
    table.add_row("Reverted", str(reverted))
    table.add_row("Already reverted", str(already))
    table.add_row("Conflicts (left alone)", str(len(conflicts)))
    table.add_row("Available BEFORE undo", f"{before.present} / {before.total}")
    table.add_row("Available AFTER undo", f"{after.present} / {after.total}")
    console.print(table)
    for conflict in conflicts[:20]:
        console.print(f"  [yellow]![/yellow] {conflict.stable_id}: {conflict.detail}")
    return 4 if conflicts else 0


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--data-dir",
        type=Path,
        default=paths.DATA_DIR,
        help="data dir holding state/state.db (default: this checkout's data/)",
    )
    p.add_argument("--dry-run", action="store_true", default=True, help="(default)")
    p.add_argument("--live", action="store_true", help="actually write state.db")
    p.add_argument(
        "--i-understand-the-risks",
        action="store_true",
        help="required companion flag for --live",
    )
    p.add_argument("--limit", type=int, default=None, help="cap the row count")


def _relink_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m apps.reconcile relink",
        description=(
            "Repoint tracks.file_path at relocated files. Dry-run by default; writes a reversal log before any change."
        ),
    )
    _add_common(p)
    p.add_argument(
        "--bucket",
        action="append",
        default=None,
        help=(f"bucket to apply, repeatable (default: relinkable-auto). allowed: {sorted(APPLICABLE_BUCKETS)}"),
    )
    p.add_argument(
        "--min-confidence",
        type=float,
        default=DEFAULT_MIN_CONFIDENCE,
        help=f"confidence floor (default {DEFAULT_MIN_CONFIDENCE}, see module docstring)",
    )
    p.add_argument("--index-cache", type=Path, default=None, help="disk index cache json")
    p.add_argument(
        "--roots",
        nargs="+",
        type=Path,
        default=None,
        help=f"disk roots to index (default: {' '.join(str(r) for r in DEFAULT_ROOTS)})",
    )
    p.add_argument("--rebuild-index", action="store_true", help="re-read every tag")
    p.add_argument("--out-dir", type=Path, default=None, help="log dir (default <data-dir>/reconcile)")
    p.add_argument("--head", type=int, default=10, help="preview rows to print")
    return p


def _undo_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m apps.reconcile relink-undo",
        description="Revert a relink run from its reversal log. Dry-run by default.",
    )
    _add_common(p)
    p.add_argument("--log", type=Path, required=True, help="reversal log CSV to consume")
    return p
