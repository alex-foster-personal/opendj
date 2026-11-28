"""Relocate-files route contract tests (sibling of ``tests/test_relocate_route.py``)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pathlib import Path

from apps.shared import paths as shared_paths
from apps.webui.server import rb_vendor
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend

from tests.test_relocate_route_support import _candidate_identity, pytestmark

pytest_plugins = ["tests.test_relocate_route_support"]

# ------------------------------------------------------------------ candidates


@pytest.mark.requirement("RECON-02")
def test_candidates_finds_basename_match(
    client: TestClient,
    library: dict[str, Path],
) -> None:
    """[if] a basename match exists on disk [then] candidates returns it ranked, [else stop]."""
    r = client.get("/api/v1/relocate/candidates/t-gone")
    assert r.status_code == 200
    body = r.json()
    assert body["original_path"] == str(library["gone"])
    assert body["vendor_id"] is None
    assert body["total"] == 1
    cand = body["candidates"][0]
    assert cand["path"] == str(library["candidate"])
    assert cand["identity_token"] == _candidate_identity(library["candidate"])
    assert "basename_exact" in cand["signals"]


@pytest.mark.requirement("RECON-02")
def test_candidates_empty_when_no_music_roots(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """[if] no music roots are present [then] candidates is empty not error, [else stop]."""
    # No configured/present music roots -> empty, not an error.
    monkeypatch.setattr(shared_paths, "MUSIC_ROOTS", [tmp_path / "does-not-exist"])
    r = client.get("/api/v1/relocate/candidates/t-gone")
    assert r.status_code == 200
    body = r.json()
    assert body == {
        "stable_id": "t-gone",
        "original_path": body["original_path"],
        "vendor_id": None,
        "total": 0,
        "candidates": [],
    }


@pytest.mark.requirement("RECON-02")
def test_candidates_empty_for_streaming_and_pathless(client: TestClient) -> None:
    """[if] track is streaming or pathless [then] candidates is empty, [else stop]."""
    for sid in ("t-stream", "t-nopath"):
        r = client.get(f"/api/v1/relocate/candidates/{sid}")
        assert r.status_code == 200
        body = r.json()
        assert body["original_path"] is None
        assert body["total"] == 0
        assert body["candidates"] == []


@pytest.mark.requirement("RECON-02")
def test_candidates_unknown_track_404(client: TestClient) -> None:
    """[if] stable id is unknown [then] candidates 404s, [else stop]."""
    r = client.get("/api/v1/relocate/candidates/nope")
    assert r.status_code == 404


@pytest.mark.requirement("RECON-02")
def test_candidates_uses_rekordbox_vendor_mapping(
    backend: InMemoryBackend,
    library: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] vendor mapping has a folder path [then] candidates use it, [else stop]."""
    # rekordbox FolderPath + vendor_id win over the state-layer path.
    dead_rb_path = str(library["gone"].parent / "moved.mp3")
    meta = rb_vendor.RbRowMeta(
        vendor_id="99",
        folder_path=dead_rb_path,
        analysis_data_path=None,
        comment=None,
        genre=None,
        play_count=0,
    )
    monkeypatch.setattr(
        rb_vendor,
        "bulk_rb_meta",
        lambda stable_ids: {"t-gone": meta} if "t-gone" in stable_ids else {},
    )
    app = create_app(
        backend=backend,
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        mount_frontend=False,
    )
    with TestClient(app) as c:
        body = c.get("/api/v1/relocate/candidates/t-gone").json()
    assert body["original_path"] == dead_rb_path
    assert body["vendor_id"] == "99"
