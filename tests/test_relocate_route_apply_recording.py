"""Relocate-files route contract tests (sibling of ``tests/test_relocate_route.py``)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from apps.webui.server.backend import InMemoryBackend

from tests.test_relocate_route_support import (
    TRACK_SECONDS,
    _apply_body,
    _current_etag,
    _write_wav,
    pytestmark,
)

pytest_plugins = ["tests.test_relocate_route_support"]

# ----- same-recording guard (RECON-07) ----------------------------------


@pytest.mark.requirement("RECON-07")
def test_apply_accepts_candidate_within_one_percent(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
) -> None:
    """[if] length within 1% [then] apply accepts candidate, [else stop]."""
    _write_wav(library["candidate"], TRACK_SECONDS * 1.005)
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=_apply_body(library),
        headers={"If-Match": _current_etag(backend, "t-gone")},
    )
    assert r.status_code == 200, "if a 0.5 % longer candidate is refused then the same-recording gate is too tight"
    assert backend.get_track("t-gone").file_path == str(library["candidate"])


@pytest.mark.requirement("RECON-07")
def test_apply_refuses_different_length_recording_without_writing(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
) -> None:
    """[if] length outside tolerance [then] apply 409s without write, [else stop]."""
    # Carmen's wrong recording was 4.1 % short of the release.
    _write_wav(library["candidate"], TRACK_SECONDS * 0.959)
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=_apply_body(library),
        headers={"If-Match": _current_etag(backend, "t-gone")},
    )
    assert r.status_code == 409, "if a 4 % shorter candidate is adopted then relocate can swap in a different recording"
    assert r.json()["detail"]["code"] == "RELOCATE_DIFFERENT_RECORDING"
    assert backend.get_track("t-gone").file_path == str(library["gone"]), (
        "if the path moved then a refused relocate still wrote"
    )


@pytest.mark.requirement("RECON-07")
def test_apply_refuses_candidate_with_unreadable_length(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
) -> None:
    """[if] duration unreadable [then] apply 422s without write, [else stop]."""
    library["candidate"].write_bytes(b"\x00" * 100)
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=_apply_body(library),
        headers={"If-Match": _current_etag(backend, "t-gone")},
    )
    assert r.status_code == 422, "if an unreadable length passes then the gate fails open"
    assert r.json()["detail"]["code"] == "RELOCATE_SAME_RECORDING_UNVERIFIABLE"
    assert backend.get_track("t-gone").file_path == str(library["gone"])


@pytest.mark.requirement("RECON-07")
def test_apply_override_adopts_different_length_recording(
    client: TestClient,
    backend: InMemoryBackend,
    library: dict[str, Path],
) -> None:
    """[if] override flag set [then] different length may apply, [else stop]."""
    _write_wav(library["candidate"], TRACK_SECONDS * 1.5)
    r = client.post(
        "/api/v1/relocate/t-gone/apply",
        json=_apply_body(library, allow_different_recording=True),
        headers={"If-Match": _current_etag(backend, "t-gone")},
    )
    assert r.status_code == 200, "if the explicit override is refused then a deliberate re-master swap is impossible"
    assert backend.get_track("t-gone").file_path == str(library["candidate"])
