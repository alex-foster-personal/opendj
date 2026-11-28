"""Coverage ledger helpers for release discovery."""

from __future__ import annotations

from typing import Literal

from apps.compatint.schema import (
    DiscoveryCoverageAxis,
    MixxxDiscoveryResult,
    MultiVendorDiscoveryReport,
    VendorListKind,
)

_CoverageStatus = Literal["partial", "complete"]


def build_discovery_coverage(*, acquired: int, denominator: int) -> DiscoveryCoverageAxis:
    if acquired < 0 or denominator < 0:
        raise ValueError("coverage counts must be non-negative")
    if acquired > denominator:
        raise ValueError("acquired exceeds discovery denominator")
    status: _CoverageStatus = "complete" if acquired == denominator and denominator > 0 else "partial"
    return DiscoveryCoverageAxis(acquired=acquired, denominator=denominator, status=status)


def format_mixxx_discovery_coverage_line(result: MixxxDiscoveryResult) -> str:
    cov = result.discovery_coverage
    return f"Mixxx discovery coverage: {cov.acquired}/{cov.denominator} ({result.list_kind} set; not exhaustive)"


def render_discovery_report(result: MixxxDiscoveryResult) -> str:
    lines = [
        format_mixxx_discovery_coverage_line(result),
        f"Mixxx stable releases recorded: {len(result.stable_releases)}",
        f"Mixxx release gaps recorded: {len(result.gaps)}",
    ]
    return "\n".join(lines) + "\n"


def format_vendor_axis_line(
    vendor: str,
    channel: str | None,
    axis_name: str,
    axis: DiscoveryCoverageAxis,
    list_kind: VendorListKind | None,
) -> str:
    prefix = f"{vendor} {channel} " if channel else f"{vendor} "
    kind_hint = f" ({list_kind} set; not exhaustive)" if list_kind else ""
    return f"{prefix}{axis_name} coverage: {axis.acquired}/{axis.denominator}{kind_hint}"


def render_multi_vendor_report(report: MultiVendorDiscoveryReport) -> str:
    lines: list[str] = []
    for discovery, bundle in report.vendors:
        vendor = discovery.vendor
        for ch in discovery.channels:
            lines.append(
                format_vendor_axis_line(
                    vendor,
                    ch.channel,
                    "discovery",
                    ch.discovery_coverage,
                    ch.list_kind,
                )
            )
            lines.append(f"{vendor} {ch.channel} stable releases recorded: {len(ch.stable_releases)}")
        lines.append(format_vendor_axis_line(vendor, None, "acquisition", bundle.acquisition, None))
        lines.append(format_vendor_axis_line(vendor, None, "extraction", bundle.extraction, None))
    return "\n".join(lines) + "\n"
