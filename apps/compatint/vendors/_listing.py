"""Parse captured vendor release-listing HTML from offline stubs."""

from __future__ import annotations

import re
from html.parser import HTMLParser

from apps.compatint.coverage import build_discovery_coverage
from apps.compatint.schema import StableReleaseRecord, VendorChannel, VendorChannelDiscoveryResult

_PRERELEASE_MARKERS = (
    "-beta",
    "-alpha",
    "-rc",
    "beta",
    "alpha",
    "rc",
    "snapshot",
)


def _is_prerelease_identifier(identifier: str) -> bool:
    lowered = identifier.lower()
    return any(marker in lowered for marker in _PRERELEASE_MARKERS)


def is_stable_release_identifier(identifier: str) -> bool:
    if not re.fullmatch(r"\d+\.\d+(?:\.\d+)?(?:[.-][\w]+)?", identifier):
        return False
    return not _is_prerelease_identifier(identifier)


class _StubListingParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_row = False
        self._version: str | None = None
        self._date: str | None = None
        self._url: str | None = None
        self.rows: list[tuple[str, str | None, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        if tag.lower() == "div" and attr.get("class") == "release-row":
            self._in_row = True
            self._version = attr.get("data-version")
            self._date = attr.get("data-date")
            self._url = None
        if self._in_row and tag.lower() == "a":
            href = attr.get("href")
            if href:
                self._url = href

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "div" and self._in_row:
            if self._version and self._url:
                self.rows.append((self._version, self._date, self._url))
            self._in_row = False
            self._version = None
            self._date = None
            self._url = None


def parse_stub_listing(html: str) -> list[tuple[str, str | None, str]]:
    parser = _StubListingParser()
    parser.feed(html)
    return parser.rows


def discover_listing_channel(
    vendor: str,
    channel: VendorChannel,
    html: str,
    source: str,
) -> VendorChannelDiscoveryResult:
    """Stable releases for one vendor channel from a captured listing page."""
    rows = parse_stub_listing(html)
    stable: list[StableReleaseRecord] = []
    for version, released_on, primary_url in rows:
        if not is_stable_release_identifier(version):
            continue
        stable.append(
            StableReleaseRecord(
                vendor=vendor,
                identifier=version,
                platforms=[channel],
                released_on=released_on,
                primary_url=primary_url,
            )
        )
    coverage = build_discovery_coverage(acquired=len(stable), denominator=len(rows))
    return VendorChannelDiscoveryResult(
        vendor=vendor,
        channel=channel,
        list_kind="discovered",
        exhaustive=False,
        source=source,
        stable_releases=stable,
        discovery_coverage=coverage,
    )
