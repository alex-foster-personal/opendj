"""Shared fixtures and helpers for relocate route contract tests."""

from __future__ import annotations

import sys
import wave
from collections.abc import Iterator
from os import PathLike
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from apps.reconcile import locate
from apps.shared import paths as shared_paths
from apps.webui.server import rb_vendor
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend, Track

# This module exercises live-write MECHANICS against tmp fixtures, so it runs
# with the one-way rekordbox import gate ON (root conftest reads the marker).
# It never touches a real rekordbox target.
pytestmark = pytest.mark.rekordbox_writeback


TRACK_SECONDS = 2.0


def _write_wav(path: Path, seconds: float) -> Path:
    """A real, silent 8 kHz mono WAV whose header length is ``seconds``."""
    rate = 8000
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(1)
        out.setframerate(rate)
        out.writeframes(b"\x80" * int(rate * seconds))
    return path


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """One real candidate file under a fake music root; one dead path."""
    music_root = tmp_path / "music"
    music_root.mkdir()
    candidate = _write_wav(music_root / "track.wav", TRACK_SECONDS)
    monkeypatch.setattr(shared_paths, "MUSIC_ROOTS", [music_root])
    monkeypatch.setattr(rb_vendor, "bulk_rb_meta", lambda stable_ids: {})
    return {
        "candidate": candidate,
        "gone": tmp_path / "elsewhere" / "track.wav",
    }


@pytest.fixture
def backend(library: dict[str, Path]) -> InMemoryBackend:
    b = InMemoryBackend()
    b.seed_track(
        Track(
            stable_id="t-gone",
            title="Vanished",
            artist="A",
            duration_ms=int(TRACK_SECONDS * 1000),
            file_path=str(library["gone"]),
        )
    )
    b.seed_track(Track(stable_id="t-stream", title="Streamy", artist="B", file_path="tidal:12345"))
    b.seed_track(Track(stable_id="t-nopath", title="Pathless", artist="C", file_path=None))
    return b


@pytest.fixture
def client(backend: InMemoryBackend) -> Iterator[TestClient]:
    app = create_app(
        backend=backend,
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        mount_frontend=False,
    )
    with TestClient(app) as c:
        yield c


def _current_etag(backend: InMemoryBackend, stable_id: str) -> str:
    from apps.webui.server.etag import compute_etag

    track = backend.get_track(stable_id)
    return compute_etag(track.stable_id, track.updated_at)


def _candidate_identity(path: Path) -> str:
    stat_result = path.stat()
    return ":".join(
        str(value)
        for value in (
            stat_result.st_dev,
            stat_result.st_ino,
            stat_result.st_size,
            stat_result.st_mtime_ns,
        )
    )


def _apply_body(
    library: dict[str, Path],
    *,
    confirm: bool = True,
    vendor_id: str | None = None,
    allow_different_recording: bool | None = None,
) -> dict[str, object]:
    body: dict[str, object] = {
        "new_path": str(library["candidate"]),
        "expected_candidate_identity": _candidate_identity(library["candidate"]),
        "expected_original_path": str(library["gone"]),
        "expected_vendor_id": vendor_id,
        "confirm": confirm,
    }
    if allow_different_recording is not None:
        body["allow_different_recording"] = allow_different_recording
    return body


def _vendor_meta(vendor_id: str, original_path: Path) -> rb_vendor.RbRowMeta:
    return rb_vendor.RbRowMeta(
        vendor_id=vendor_id,
        folder_path=str(original_path),
        analysis_data_path=None,
        comment=None,
        genre=None,
        play_count=0,
    )


def _swap_candidate_after_scan(
    monkeypatch: pytest.MonkeyPatch,
    candidate: Path,
) -> None:
    original_find = locate.find_candidates

    def _swap(*args: Any, **kwargs: Any) -> list[locate.Candidate]:
        found = original_find(*args, **kwargs)
        replacement = candidate.with_suffix(".replacement")
        replacement.write_bytes(b"replacement bytes")
        replacement.replace(candidate)
        return found

    monkeypatch.setattr(locate, "find_candidates", _swap)


def _swap_candidate_after_mutation_guard_opens(
    monkeypatch: pytest.MonkeyPatch,
    candidate: Path,
) -> None:
    """Replace the pathname after the mutation-boundary FD has opened."""
    from apps.webui.server.routes import relocate as relocate_routes

    original_open = relocate_routes._open_candidate_file
    opens = 0

    def _open_then_swap(new_path: str, expected_identity: str | None = None):
        nonlocal opens
        checked, descriptor = original_open(new_path, expected_identity)
        opens += 1
        if opens == 2:
            replacement = candidate.with_suffix(".guard-replacement")
            replacement.write_bytes(b"replacement after guard open")
            replacement.replace(candidate)
        return checked, descriptor

    monkeypatch.setattr(relocate_routes, "_open_candidate_file", _open_then_swap)


__all__ = [
    "TRACK_SECONDS",
    "pytestmark",
    "library",
    "backend",
    "client",
    "_write_wav",
    "_current_etag",
    "_candidate_identity",
    "_apply_body",
    "_vendor_meta",
    "_swap_candidate_after_scan",
    "_swap_candidate_after_mutation_guard_opens",
]
