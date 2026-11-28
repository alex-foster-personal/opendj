"""Three-host benchmark provenance refusal (TESTINFRA-14743, issue #13040)."""

from __future__ import annotations

from typing import Any

import pytest

from apps.analysis_bench import parity
from scripts.perf.benchmark_provenance import BenchmarkProvenanceError, accept_benchmark_evidence


def _identity(system: str, machine: str, *, wsl: bool = False) -> dict[str, Any]:
    return {"system": system, "machine": machine, "wsl": wsl, "node": "fixture"}


def _complete_host_provenance() -> dict[str, Any]:
    return {
        parity.HOST_MACOS_ARM64: {"identity": _identity("darwin", "arm64")},
        parity.HOST_LINUX_X86_64: {"identity": _identity("linux", "x86_64")},
        parity.HOST_WINDOWS_X86_64: {"identity": _identity("windows", "x86_64")},
    }


@pytest.mark.requirement("TESTINFRA-14743")
def test_accept_complete_host_provenance() -> None:
    """[if] all required host provenance is present [then] evidence is accepted, [else stop]."""
    accept_benchmark_evidence({"host_provenance": _complete_host_provenance()})


@pytest.mark.requirement("TESTINFRA-14743")
def test_refuse_missing_host_provenance_record() -> None:
    """[if] one required host provenance record is absent [then] evidence is refused, [else stop]."""
    records = _complete_host_provenance()
    del records[parity.HOST_LINUX_X86_64]
    with pytest.raises(BenchmarkProvenanceError, match="Linux x86_64"):
        accept_benchmark_evidence({"host_provenance": records})


@pytest.mark.requirement("TESTINFRA-14743")
def test_refuse_invalid_host_identity() -> None:
    """[if] a provenance record has an invalid host identity [then] evidence is refused, [else stop]."""
    records = _complete_host_provenance()
    records[parity.HOST_MACOS_ARM64]["identity"]["machine"] = "x86_64"
    with pytest.raises(BenchmarkProvenanceError, match="arm64"):
        accept_benchmark_evidence({"host_provenance": records})
