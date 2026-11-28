"""Dry-run store trim report types and rendering (issue #11537).

Measurement lives in :mod:`apps.stems.store_trim` so ``apps.shared`` does not
import other ``apps`` packages. The state CLI reaches that module through
``importlib`` at runtime.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

_CATEGORY_ORDER = (
    "flac_stem_reencode",
    "orphan_or_duplicate_stem_bundles",
    "state_db_vacuum",
    "orphaned_anlz_cache",
    "rotated_logs",
)


@dataclass(frozen=True)
class TrimCategory:
    """One reclaimable category; every category is reported even at zero bytes."""

    key: str
    label: str
    reclaimable_bytes: int
    items: int
    detail: str = ""


@dataclass(frozen=True)
class TrimDenominator:
    """Stem bundles whose track row is still live in ``state.db``."""

    live_row_bundles: int
    stem_directories: int


@dataclass(frozen=True)
class TrimReport:
    data_dir: Path
    denominator: TrimDenominator
    categories: tuple[TrimCategory, ...]


def _format_bytes(n: int) -> str:
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.2f} GiB"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.0f} MiB"
    if n >= 1_000:
        return f"{n / 1_000:.0f} KiB"
    return f"{n} B"


def format_trim_report(report: TrimReport) -> str:
    """Human-readable dry-run report for stdout."""
    plural = "y" if report.denominator.stem_directories == 1 else "ies"
    lines = [
        "STORE TRIM (dry-run, no writes)",
        f"data dir: {report.data_dir}",
        (
            "denominator: "
            f"{report.denominator.live_row_bundles} stem bundle(s) with a live track row "
            f"({report.denominator.stem_directories} director{plural} under stem roots)"
        ),
        "",
    ]
    for category in report.categories:
        extra = f"; {category.detail}" if category.detail else ""
        lines.append(
            f"[{category.key}] {category.label}: reclaimable {_format_bytes(category.reclaimable_bytes)} "
            f"({category.items} item(s){extra})"
        )
    return "\n".join(lines) + "\n"


def category_map(report: TrimReport) -> Mapping[str, TrimCategory]:
    return {category.key: category for category in report.categories}


def category_order() -> tuple[str, ...]:
    return _CATEGORY_ORDER


__all__ = [
    "TrimCategory",
    "TrimDenominator",
    "TrimReport",
    "category_map",
    "category_order",
    "format_trim_report",
]
