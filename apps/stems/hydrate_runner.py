"""Shared indexed stem hydration runner for job subprocesses (issue #2630)."""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from apps.cloud import stem_hydration, stem_index
from apps.cloud.stem_hydrate_policy import STEM_HYDRATE_POLICY_REFUSED
from apps.cloud.stem_source import StemSourceError, resolve_stem_hydration_source
from apps.stems.job import PROGRESS_TRACK_KEY, stems_root


class HydrateRunnerError(RuntimeError):
    """One or more tracks failed hydration."""

    def __init__(self, message: str, *, report: HydrateRunReport | None = None) -> None:
        super().__init__(message)
        self.report = report


@dataclasses.dataclass(frozen=True)
class HydrateRunReport:
    hydrated: int = 0
    already_local: int = 0
    policy_refused: int = 0
    other_errors: int = 0
    details: tuple[str, ...] = ()


def _emit(progress: float, message: str, **extra: object) -> None:
    line = json.dumps(
        {"progress": round(float(progress), 4), "message": message, **extra},
        separators=(",", ":"),
    )
    print(line, flush=True)


def hydrate_stable_ids(
    stable_ids: list[str],
    data_dir: Path,
    *,
    refresh_index: bool = True,
) -> HydrateRunReport:
    """Hydrate ``stable_ids`` through the production stem hydration path."""
    source = resolve_stem_hydration_source(data_dir)
    if source is None:
        raise HydrateRunnerError(
            "no stem hydration source (need R2 credentials or a configured hub)"
        )
    if refresh_index:
        source.refresh_index(data_dir, force=True)
    index = stem_index.load_cached_index(data_dir)
    stems_dir = stems_root(data_dir)
    hydrated = 0
    already_local = 0
    policy_refused = 0
    other_errors = 0
    details: list[str] = []
    total = len(stable_ids)
    for offset, stable_id in enumerate(stable_ids, start=1):
        if stable_id not in index:
            other_errors += 1
            details.append(f"{stable_id} (not indexed)")
            continue
        try:
            outcome = stem_hydration.hydrate_one(
                stable_id,
                data_dir=data_dir,
                source=source,
                index=index,
                stems_dir=stems_dir,
                skip_reserved=False,
            )
        except StemSourceError as exc:
            other_errors += 1
            details.append(f"{stable_id} ({exc.code}: {exc.message})")
            continue
        if outcome.status == "hydrated":
            hydrated += 1
            _emit(
                offset / total,
                f"hydrated {stable_id}",
                **{PROGRESS_TRACK_KEY: stable_id},
            )
        elif outcome.status == "already_local":
            already_local += 1
            _emit(
                offset / total,
                f"hydrated {stable_id}",
                **{PROGRESS_TRACK_KEY: stable_id},
            )
        elif outcome.code == STEM_HYDRATE_POLICY_REFUSED:
            policy_refused += 1
            details.append(
                f"{stable_id} ({outcome.code}: {outcome.reason or 'failed'})"
            )
        else:
            other_errors += 1
            details.append(
                f"{stable_id} ({outcome.status}: {outcome.reason or 'failed'})"
            )
    report = HydrateRunReport(
        hydrated=hydrated,
        already_local=already_local,
        policy_refused=policy_refused,
        other_errors=other_errors,
        details=tuple(details),
    )
    if policy_refused + other_errors > 0:
        summary = (
            f"hydration failed: {policy_refused} policy refused, {other_errors} other errors"
        )
        if details:
            summary = f"{summary}: {'; '.join(details[:10])}"
        raise HydrateRunnerError(summary, report=report)
    return report


__all__ = ["HydrateRunReport", "HydrateRunnerError", "hydrate_stable_ids"]
