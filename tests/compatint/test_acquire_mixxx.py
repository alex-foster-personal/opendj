"""Mixxx release-notes acquisition with a failure ledger (COMPATINT-15895).

[if] Mixxx release notes are acquired [then] each page is captured with its provenance and hash, or ledgered as a failure, [else stop].
"""

from __future__ import annotations

import hashlib
import socket
from pathlib import Path

import pytest

from apps.compatint.acquire import AcquireFailure, acquire_notes, mixxx_release_notes_url
from apps.compatint.schema import StableReleaseRecord

pytestmark = pytest.mark.requirement("COMPATINT-15895")

_FIXTURE = Path(__file__).parent / "fixtures" / "mixxx_release_notes.html"
_CAPTURED_AT = "2026-11-17T03:00:00Z"


def _release(identifier: str, released_on: str) -> StableReleaseRecord:
    return StableReleaseRecord(
        vendor="Mixxx",
        identifier=identifier,
        platforms=["linux", "macos", "windows"],
        released_on=released_on,
        primary_url=f"https://downloads.mixxx.org/releases/{identifier}/",
    )


def _served(pages: dict[str, bytes]):
    """A fetcher that serves recorded bytes by URL and raises for any other URL."""

    def fetch(url: str) -> bytes:
        if url not in pages:
            raise ConnectionError(f"no route to {url}")
        return pages[url]

    return fetch


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("acquisition touched the network")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


def test_recorded_note_is_captured_with_url_time_and_fixture_sha256() -> None:
    """[if] a note URL is served from the recorded fixture [then] one note carries its URL, capture time and the fixture's sha256, [else stop]."""
    release = _release("2.5.1", "2025-04-25")
    url = mixxx_release_notes_url(release)
    body = _FIXTURE.read_bytes()
    result = acquire_notes([release], _served({url: body}), now=lambda: _CAPTURED_AT)
    assert result.failures == []
    assert len(result.notes) == 1
    note = result.notes[0]
    assert (note.primary_url, note.captured_at) == (url, _CAPTURED_AT)
    assert note.content_sha256 == hashlib.sha256(body).hexdigest()
    assert note.content == body
    assert (note.release, note.platforms, note.released_on) == ("2.5.1", ("linux", "macos", "windows"), "2025-04-25")


def test_a_failed_fetch_is_a_failure_row_and_the_rest_are_acquired() -> None:
    """[if] the fetch for one release URL raises [then] a failure row names that URL and error and the others are acquired, [else stop]."""
    ok_a, broken, ok_b = (
        _release("2.4.2", "2024-11-26"),
        _release("2.5.4", "2025-12-14"),
        _release("2.5.6", "2026-03-25"),
    )
    body = _FIXTURE.read_bytes()
    pages = {mixxx_release_notes_url(ok_a): body, mixxx_release_notes_url(ok_b): body}
    result = acquire_notes([ok_a, broken, ok_b], _served(pages), now=lambda: _CAPTURED_AT)
    assert [note.release for note in result.notes] == ["2.4.2", "2.5.6"]
    broken_url = mixxx_release_notes_url(broken)
    assert result.failures == [
        AcquireFailure(release="2.5.4", url=broken_url, error=f"ConnectionError: no route to {broken_url}")
    ]


def test_acquisition_uses_only_the_injected_fetcher() -> None:
    """[if] notes are acquired in a test [then] only the injected fetcher is called and no socket opens, [else stop]."""
    releases = [_release("2.4.2", "2024-11-26"), _release("2.5.6", "2026-03-25")]
    asked: list[str] = []

    def fetch(url: str) -> bytes:
        asked.append(url)
        return b"<html></html>"

    result = acquire_notes(releases, fetch, now=lambda: _CAPTURED_AT)
    assert asked == [mixxx_release_notes_url(r) for r in releases]
    assert len(result.notes) == 2
