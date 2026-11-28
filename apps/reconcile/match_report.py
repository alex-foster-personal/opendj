"""Report artefacts for :mod:`apps.reconcile.match` (CSV + reversible plan JSON)."""

from __future__ import annotations

import csv
import json
import time
from collections.abc import Sequence
from pathlib import Path

from apps.reconcile import match as _match
from apps.reconcile.match_classify import RowResult

CLASSIFICATION_COLUMNS: tuple[str, ...] = (
    "stable_id",
    "bucket",
    "ambiguity",
    "tier",
    "confidence",
    "candidate_count",
    "recorded_path",
    "best_candidate_path",
    "reason",
)

REVIEW_COLUMNS: tuple[str, ...] = (
    "stable_id",
    "ambiguity",
    "tier",
    "confidence",
    "rank",
    "recorded_path",
    "candidate_path",
    "reason",
)


def write_classification_csv(results: Sequence[RowResult], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(CLASSIFICATION_COLUMNS)
        for res in results:
            best = res.best
            writer.writerow(
                [
                    res.stable_id,
                    res.bucket,
                    res.ambiguity or "",
                    res.tier or "",
                    "" if best is None else f"{best.confidence:.3f}",
                    len(res.candidates),
                    res.file_path or "",
                    "" if best is None else best.path,
                    res.reason,
                ]
            )


def write_review_csv(results: Sequence[RowResult], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(REVIEW_COLUMNS)
        for res in results:
            if res.bucket != "relinkable-ambiguous":
                continue
            for rank, cand in enumerate(res.candidates, start=1):
                writer.writerow(
                    [
                        res.stable_id,
                        res.ambiguity or "",
                        cand.tier,
                        f"{cand.confidence:.3f}",
                        rank,
                        res.file_path or "",
                        cand.path,
                        cand.reason,
                    ]
                )


def build_plan(results: Sequence[RowResult]) -> dict[str, object]:
    """Reversible auto-apply plan: every entry carries old AND new path."""
    entries = []
    for res in results:
        if res.bucket != "relinkable-auto":
            continue
        best = res.best
        if best is None:
            raise AssertionError(f"relinkable-auto row {res.stable_id} has no candidate")
        entries.append(
            {
                "stable_id": res.stable_id,
                "old_path": res.file_path,
                "new_path": best.path,
                "tier": best.tier,
                "confidence": best.confidence,
                "reason": best.reason,
            }
        )
    return {
        "version": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "auto_apply_threshold": _match.AUTO_APPLY_THRESHOLD,
        "field": "tracks.file_path",
        "reversible": True,
        "entries": entries,
    }


def write_plan_json(results: Sequence[RowResult], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(build_plan(results), indent=1), encoding="utf-8")
