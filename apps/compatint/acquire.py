"""Acquire Mixxx release-notes pages for discovered stable releases, with a failure ledger.

Each release's notes page is fetched through an injected ``fetch(url) -> bytes``
(tests never touch the network). A captured note keeps the release, its
platforms and date, the URL it came from, when it was captured and the sha256
of the exact bytes. A URL whose fetch raises becomes a failure row naming the
URL and the error; the remaining releases are still acquired, so a gap is
always visible and never a silent skip.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from apps.compatint.schema import StableReleaseRecord

#: Where Mixxx publishes the notes for a stable release: its GitHub release page.
MIXXX_RELEASE_NOTES_URL = "https://github.com/mixxxdj/mixxx/releases/tag/{identifier}"


@dataclass(frozen=True, slots=True)
class CapturedNote:
    release: str
    platforms: tuple[str, ...]
    released_on: str | None
    primary_url: str
    captured_at: str
    content_sha256: str
    content: bytes


@dataclass(frozen=True, slots=True)
class AcquireFailure:
    release: str
    url: str
    error: str


@dataclass(frozen=True, slots=True)
class NotesAcquisition:
    notes: list[CapturedNote]
    failures: list[AcquireFailure]


def mixxx_release_notes_url(release: StableReleaseRecord) -> str:
    """The notes page for one stable Mixxx release."""
    return MIXXX_RELEASE_NOTES_URL.format(identifier=release.identifier)


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def acquire_notes(
    releases: Iterable[StableReleaseRecord],
    fetch: Callable[[str], bytes],
    *,
    note_url: Callable[[StableReleaseRecord], str] = mixxx_release_notes_url,
    now: Callable[[], str] = _utc_now,
) -> NotesAcquisition:
    """Fetch every release's notes page; a fetch that raises is a failure row, never a skip."""
    notes: list[CapturedNote] = []
    failures: list[AcquireFailure] = []
    for release in releases:
        url = note_url(release)
        try:
            content = fetch(url)
        except Exception as exc:  # noqa: BLE001 - any fetch error is ledgered with its text, then the next release runs
            failures.append(AcquireFailure(release=release.identifier, url=url, error=f"{type(exc).__name__}: {exc}"))
            continue
        notes.append(
            CapturedNote(
                release=release.identifier,
                platforms=tuple(release.platforms),
                released_on=release.released_on,
                primary_url=url,
                captured_at=now(),
                content_sha256=hashlib.sha256(content).hexdigest(),
                content=content,
            )
        )
    return NotesAcquisition(notes=notes, failures=failures)
