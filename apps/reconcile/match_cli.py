"""CLI for :mod:`apps.reconcile.match` (``python -m apps.reconcile.match``)."""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from rich.table import Table

from apps.reconcile import match as _match
from apps.reconcile.index_disk import CACHE_PATH, DEFAULT_ROOTS, build_index
from apps.reconcile.match_classify import RowResult, bucket_counts, classify_rows, tier_counts
from apps.reconcile.match_report import (
    write_classification_csv,
    write_plan_json,
    write_review_csv,
)
from apps.shared import paths

console = _match.console


def _print_report(results: Sequence[RowResult], index, elapsed_s: float) -> None:
    counts = bucket_counts(results)
    table = Table(
        title=f"Link-repair classification ({len(results)} track rows)",
        show_lines=False,
    )
    table.add_column("Bucket", style="bold")
    table.add_column("Rows", justify="right")
    table.add_column("Share", justify="right")
    total = len(results) or 1
    for bucket in _match.ALL_BUCKETS:
        table.add_row(bucket, str(counts[bucket]), f"{counts[bucket] / total:.1%}")
    table.add_row("[bold]TOTAL[/bold]", f"[bold]{sum(counts.values())}[/bold]", "100.0%")
    console.print(table)

    tiers = tier_counts(results)
    ttable = Table(title="Tier that fired (first-match-wins order)")
    ttable.add_column("Tier", style="bold")
    ttable.add_column("Rows", justify="right")
    for tier in _match.TIER_ORDER:
        ttable.add_row(tier, str(tiers[tier]))
    console.print(ttable)

    amb = [r for r in results if r.bucket == "relinkable-ambiguous"]
    atable = Table(title="Ambiguity reasons")
    atable.add_column("Reason", style="bold")
    atable.add_column("Rows", justify="right")
    for kind in _match.ALL_AMBIGUITIES:
        atable.add_row(kind, str(sum(1 for r in amb if r.ambiguity == kind)))
    console.print(atable)

    used = {r.file_path for r in results if r.bucket == "present" and r.file_path}
    orphans = sum(1 for e in index.entries if e.path not in used)
    console.print(
        f"[dim]Indexed disk files not referenced by any resolving row: "
        f"{orphans} of {len(index.entries)} (the inverse problem).[/dim]"
    )
    console.print(f"[dim]Classified in {elapsed_s:.1f}s.[/dim]")


def _explain(results: Sequence[RowResult], stable_id: str) -> int:
    for res in results:
        if res.stable_id == stable_id:
            console.print(json.dumps(_result_as_dict(res), indent=1))
            return 0
    console.print(f"[red]no row with stable_id {stable_id}[/red]")
    return 1


def _result_as_dict(res: RowResult) -> dict[str, object]:
    return {
        "stable_id": res.stable_id,
        "file_path": res.file_path,
        "bucket": res.bucket,
        "ambiguity": res.ambiguity,
        "tier": res.tier,
        "reason": res.reason,
        "candidates": [asdict(c) for c in res.candidates],
    }


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m apps.reconcile.match",
        description=(
            "Score relink candidates and classify every state.db track row. "
            "Read-only: writes report artefacts, never state.db, never audio."
        ),
    )
    p.add_argument(
        "--data-dir",
        type=Path,
        default=paths.DATA_DIR,
        help="data dir holding state/state.db and master.plain.db",
    )
    p.add_argument(
        "--roots",
        nargs="+",
        type=Path,
        default=None,
        help=f"disk roots to index (default: {' '.join(str(r) for r in DEFAULT_ROOTS)})",
    )
    p.add_argument(
        "--cache",
        type=Path,
        default=None,
        help="index cache json (default <data-dir>/state/disk-audio-index.json)",
    )
    p.add_argument("--rebuild-index", action="store_true", help="re-read every tag")
    p.add_argument("--limit", type=int, default=None, help="classify only the first N rows")
    p.add_argument("--out-dir", type=Path, default=None, help="report dir (default <data-dir>/reconcile)")
    p.add_argument("--explain", default=None, help="dump one stable_id's candidates")
    p.add_argument("--no-reports", action="store_true", help="print only, write no report files")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    state_db = _match.state_db_path(args.data_dir)
    if not state_db.exists():
        console.print(f"[red]state DB not found at {state_db}[/red]")
        return 1
    rb_db = args.data_dir / "master.plain.db"
    if not rb_db.exists():
        console.print(
            f"[yellow]{rb_db} absent: no expected file sizes, so the "
            f"'basename-size' tier cannot fire this run.[/yellow]"
        )

    console.print(f"[bold]Step 1:[/bold] reading rows from {state_db} (read-only)")
    rows = _match.load_track_rows(state_db, rb_db=rb_db)
    console.print(f"  {len(rows)} track rows")
    if args.limit is not None:
        rows = rows[: args.limit]
        console.print(f"  limited to {len(rows)} rows")

    roots = args.roots if args.roots else list(DEFAULT_ROOTS)
    cache = args.cache if args.cache else args.data_dir / "state" / CACHE_PATH.name
    console.print(f"[bold]Step 2:[/bold] indexing {', '.join(str(r) for r in roots)}")
    index, stats = build_index(roots, cache_path=cache, rebuild=args.rebuild_index)
    console.print(
        f"  {stats.walked} audio files ({index.unique_basenames()} distinct basenames), "
        f"{stats.tag_reads} tag reads, {stats.reused} cache hits"
    )

    console.print("[bold]Step 3:[/bold] classifying")
    started = time.monotonic()
    results = classify_rows(rows, index)
    elapsed = time.monotonic() - started

    if args.explain:
        return _explain(results, args.explain)

    if not args.no_reports:
        out_dir = args.out_dir if args.out_dir else args.data_dir / "reconcile"
        write_classification_csv(results, out_dir / "link-repair-classification.csv")
        write_review_csv(results, out_dir / "link-repair-review.csv")
        write_plan_json(results, out_dir / "link-repair-plan.json")
        console.print(f"[bold]Step 4:[/bold] reports written to {out_dir}")

    _print_report(results, index, elapsed)
    return 0
