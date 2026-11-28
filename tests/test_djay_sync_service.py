"""Ratings apply provenance artefact on rb-djay sync status (issue #15320).

[if] get_status runs [then] it lists ratings-apply-result freshness without reading JSON, [else stop].
"""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import patch

import pytest

from apps.sync import djay_sync_service

pytestmark = pytest.mark.requirement("PLATFORM-16429")

_ARTEFACT = "ratings-apply-result.json"


@pytest.fixture
def sync_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect SYNC_DIR to a disposable directory."""
    monkeypatch.setattr(djay_sync_service, "SYNC_DIR", tmp_path)
    return tmp_path


def _artefact(status: dict) -> dict:
    return status["artefacts"][_ARTEFACT]


def test_status_ratings_apply_result_absent(sync_dir: Path) -> None:
    """[if] no ratings apply result artifact exists [then] mtime is null, [else stop]."""
    entry = _artefact(djay_sync_service.get_status())
    assert entry["path"].endswith(_ARTEFACT)
    assert entry["mtime"] is None


def test_status_ratings_apply_result_present(sync_dir: Path) -> None:
    """[if] a ratings apply result artifact exists [then] status reports path and mtime, [else stop]."""
    path = sync_dir / _ARTEFACT
    path.write_bytes(b"{}")
    entry = _artefact(djay_sync_service.get_status())
    assert entry["path"] == str(path)
    assert isinstance(entry["mtime"], float)
    assert entry["mtime"] > 0


def test_status_ratings_apply_result_does_not_read_contents(sync_dir: Path) -> None:
    """[if] sync status is requested [then] provenance JSON is not read, [else stop]."""
    path = sync_dir / _ARTEFACT
    path.write_bytes(b'{"kind":"ratings-apply-result"}')

    original_read_text = Path.read_text

    def _guard(self: Path, *args: object, **kwargs: object) -> str:
        if self == path:
            raise AssertionError("get_status must not read ratings-apply-result.json")
        return original_read_text(self, *args, **kwargs)

    with patch.object(Path, "read_text", _guard):
        entry = _artefact(djay_sync_service.get_status())
    assert entry["mtime"] is not None


def test_status_ratings_apply_result_mtime_updates(sync_dir: Path) -> None:
    """[if] the artifact changes on disk [then] mtime updates without a read, [else stop]."""
    path = sync_dir / _ARTEFACT
    path.write_bytes(b"v1")
    mtime1 = _artefact(djay_sync_service.get_status())["mtime"]
    assert mtime1 is not None

    time.sleep(0.05)
    path.write_bytes(b"v2-longer")
    mtime2 = _artefact(djay_sync_service.get_status())["mtime"]
    assert mtime2 is not None
    assert mtime2 >= mtime1
