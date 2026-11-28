"""Discover stable releases for registered closed vendors from captured listing stubs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from apps.compatint.coverage import build_discovery_coverage, render_multi_vendor_report
from apps.compatint.schema import (
    MultiVendorDiscoveryReport,
    VendorChannel,
    VendorCoverageBundle,
    VendorDiscoveryResult,
)
from apps.compatint.vendors import VendorAdapterSpec, all_vendors, ensure_vendor_adapters_loaded


def _ensure_channel_stub(
    stubs: dict[str, Any],
    vendor: str,
    channel: VendorChannel,
) -> tuple[str, str]:
    vendor_blob = stubs.get(vendor)
    if not isinstance(vendor_blob, dict):
        raise TypeError(f"stubs missing vendor entry: {vendor}")
    channel_blob = vendor_blob.get(channel)
    if not isinstance(channel_blob, dict):
        raise TypeError(f"stubs missing {vendor} channel: {channel}")
    source = channel_blob.get("source")
    html = channel_blob.get("html")
    if not isinstance(source, str) or not source:
        raise TypeError(f"stubs missing source for {vendor} {channel}")
    if not isinstance(html, str):
        raise TypeError(f"stubs missing html for {vendor} {channel}")
    return source, html


def load_vendor_stubs(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError(f"{path}: vendor stubs must be a JSON object")
    return payload


def discover_vendor(spec: VendorAdapterSpec, stubs: dict[str, Any]) -> VendorDiscoveryResult:
    channel_results = []
    for channel in spec.channels:
        source, html = _ensure_channel_stub(stubs, spec.name, channel)
        channel_results.append(spec.discover_channel(channel, html, source))
    return VendorDiscoveryResult(vendor=spec.name, channels=tuple(channel_results))


def build_vendor_coverage_bundle(result: VendorDiscoveryResult) -> VendorCoverageBundle:
    discovery_by_channel = {ch.channel: ch.discovery_coverage for ch in result.channels}
    eligible = sum(len(ch.stable_releases) for ch in result.channels)
    zero_axis = build_discovery_coverage(acquired=0, denominator=eligible)
    return VendorCoverageBundle(
        discovery_by_channel=discovery_by_channel,
        acquisition=zero_axis,
        extraction=build_discovery_coverage(acquired=0, denominator=eligible),
    )


def discover_all_vendors(stubs: dict[str, Any]) -> MultiVendorDiscoveryReport:
    ensure_vendor_adapters_loaded()
    entries: list[tuple[VendorDiscoveryResult, VendorCoverageBundle]] = []
    for spec in all_vendors():
        discovery = discover_vendor(spec, stubs)
        entries.append((discovery, build_vendor_coverage_bundle(discovery)))
    return MultiVendorDiscoveryReport(vendors=tuple(entries))


def render_vendor_discovery_report(report: MultiVendorDiscoveryReport) -> str:
    return render_multi_vendor_report(report)


def report_to_corpus_dict(report: MultiVendorDiscoveryReport) -> dict[str, Any]:
    vendors_out: list[dict[str, Any]] = []
    for discovery, bundle in report.vendors:
        channels_out = [
            {
                "channel": ch.channel,
                "list_kind": ch.list_kind,
                "exhaustive": ch.exhaustive,
                "discovery_source": ch.source,
                "stable_releases": [
                    {
                        "vendor": r.vendor,
                        "identifier": r.identifier,
                        "platforms": r.platforms,
                        "released_on": r.released_on,
                        "primary_url": r.primary_url,
                    }
                    for r in ch.stable_releases
                ],
                "discovery_coverage": {
                    "acquired": ch.discovery_coverage.acquired,
                    "denominator": ch.discovery_coverage.denominator,
                    "status": ch.discovery_coverage.status,
                },
            }
            for ch in discovery.channels
        ]
        vendors_out.append(
            {
                "vendor": discovery.vendor,
                "channels": channels_out,
                "acquisition_coverage": {
                    "acquired": bundle.acquisition.acquired,
                    "denominator": bundle.acquisition.denominator,
                    "status": bundle.acquisition.status,
                },
                "extraction_coverage": {
                    "acquired": bundle.extraction.acquired,
                    "denominator": bundle.extraction.denominator,
                    "status": bundle.extraction.status,
                },
            }
        )
    return {"vendors": vendors_out}
