"""The no-rekordbox path, and the two ways a folder lies about being empty.

A tester without rekordbox has to be able to reach a working library, and
the library they reach has to be honest that nothing in it is analysed.
Separately, macOS answers a permission-blocked directory listing with an
EMPTY listing, so "0 files" is a sentence this code is not allowed to say
without first proving it was allowed to look.

Single-line intent:
  - if a folder import writes a bpm or a key then a tag-only library is
    being passed off as an analysed one
  - if a denied folder reports 0 audio files then the operator is told their
    music is missing when it is only unreadable
  - if an evicted iCloud placeholder is opened then reading the library
    triggers a download of it
  - if the denied list is dropped from the outcome then a count taken behind
    a permission wall travels without its caveat

Shared fixtures and helpers for the ``test_setup_folder_*`` siblings.
Supersedes: monolithic ``tests/engine_core/test_setup_folder.py``.
"""

from __future__ import annotations

import os
import struct
import wave
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.engine_core.config import EngineConfig
from apps.engine_core.jobs.store import JobStore
from apps.engine_core.setup.api import router
from tests.engine_core.conftest import build_identity
from tests.platform_capabilities import posix_permission_denial_supported

API = "/api/v1/setup"

_CAN_TEST_PERMISSION_DENIAL = posix_permission_denial_supported(os.name, getattr(os, "geteuid", None))


def _write_wav(path: Path, seconds: float = 0.1) -> Path:
    """A real, playable wav. Not a stub: the tag reader has to be able to read it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(44100 * seconds)
    with wave.open(str(path), "w") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(44100)
        handle.writeframes(struct.pack("<" + "h" * frames, *([0] * frames)))
    return path


def _emit_sink() -> tuple[list[tuple[float, str]], Callable[[float, str], None]]:
    sink: list[tuple[float, str]] = []

    def emit(progress: float, message: str) -> None:
        sink.append((progress, message))

    return sink, emit


@pytest.fixture
def library(tmp_path: Path) -> Path:
    root = tmp_path / "library"
    _write_wav(root / "one.wav")
    _write_wav(root / "nested" / "two.wav")
    _write_wav(root / "nested" / "three.wav")
    (root / "notes.txt").write_text("not audio", encoding="utf-8")
    return root


@pytest.fixture
def unreadable(tmp_path: Path) -> Iterator[Path]:
    """A directory this process genuinely cannot list.

    chmod 000 rather than a mocked PermissionError: the point of the probe is
    that it survives contact with a real refusal from the OS.
    """
    blocked = tmp_path / "blocked"
    _write_wav(blocked / "hidden.wav")
    blocked.chmod(0o000)
    try:
        yield blocked
    finally:
        blocked.chmod(0o755)


@pytest.fixture
def client(data_dir: Path, tmp_path: Path) -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    store = JobStore(tmp_path / "jobs.db", boot_id="boot-folder", owner_pid=os.getpid())
    store.recover()
    app.state.engine_cfg = EngineConfig(data_dir=data_dir)
    app.state.jobs_store = store
    app.state.build_identity = build_identity("payload")
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        store.close()
