"""Reject benchmark evidence without complete three-host provenance (issue #13040).

Test infrastructure calls ``accept_benchmark_evidence`` before treating a
benchmark submission as valid. Every required host column must carry a
provenance record whose identity matches that column's matrix slot
(``private-path-redacted``, Goal).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from apps.analysis_bench import parity
from apps.analysis_bench.rounds import RoundError


class BenchmarkProvenanceError(Exception):
    """Benchmark evidence lacks complete or valid three-host provenance."""


def _host_records(evidence: Mapping[str, Any]) -> dict[str, Any]:
    raw = evidence.get("host_provenance")
    if raw is None:
        raw = evidence.get("host_reports")
    if not isinstance(raw, dict):
        raise BenchmarkProvenanceError(
            "benchmark evidence has no host_provenance object; three-host provenance records are required"
        )
    return raw


def accept_benchmark_evidence(evidence: Mapping[str, Any]) -> None:
    """Accept benchmark evidence only when every required host provenance record is present and valid."""
    records = _host_records(evidence)
    missing = [key for key in parity.REQUIRED_HOST_COLUMNS if key not in records]
    if missing:
        names = ", ".join(parity.COLUMN_TITLES[key] for key in missing)
        raise BenchmarkProvenanceError(
            f"benchmark evidence is missing host provenance for {names}; all three hosts are required"
        )

    for column in parity.REQUIRED_HOST_COLUMNS:
        title = parity.COLUMN_TITLES[column]
        entry = records[column]
        if not isinstance(entry, dict):
            raise BenchmarkProvenanceError(f"host provenance for {title} is not an object")
        identity_raw = entry.get("identity") or entry.get("host")
        if not isinstance(identity_raw, dict) or not identity_raw:
            raise BenchmarkProvenanceError(f"host provenance for {title} has no identity")
        identity = parity.identity_from_mapping(identity_raw)
        try:
            parity.validate_column_identity(column, identity)
        except RoundError as exc:
            raise BenchmarkProvenanceError(str(exc)) from exc
