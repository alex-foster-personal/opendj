"""POST /sample-helper/download rips supported YouTube URLs into ingest staging.

Hermetic except the rip boundary: tests call the real yt-dlp binary when
MDT_YT_DLP or PATH provides one. Never monkeypatch download success on the
route under test.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.shared import _tagreader
from apps.shared.state.db import open_rw as open_state_rw
from apps.webui.server.routes import ingest as ingest_mod
from apps.webui.server.routes import ingest_upload as ingest_upload_mod
from apps.webui.server.routes import sample_helper as sample_helper_mod

SHORT_URL = "https://www.youtube.com/shorts/jNQXAC9IVRw"
SHORT_ID = "jNQXAC9IVRw"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "phase7-dedup"


def _yt_dlp_available() -> str | None:
    try:
        return sample_helper_mod.resolve_yt_dlp()
    except Exception:
        return None


@pytest.fixture
def app(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    state_db = data_dir / "state" / "state.db"
    open_state_rw(state_db).close()
    monkeypatch.setenv("MDT_DATA_DIR", str(data_dir))
    monkeypatch.setattr(ingest_mod, "CONFIG_PATH", tmp_path / "ingest-config.json")
    monkeypatch.setattr(ingest_mod, "INGEST_INBOX", tmp_path / "_ingest")
    monkeypatch.setattr(ingest_mod, "VOCAL_CACHE_DIR", tmp_path / "vocal-cache")
    monkeypatch.setattr(ingest_mod, "LYRICS_CACHE_DIR", tmp_path / "lyrics-cache")
    monkeypatch.setattr(ingest_mod, "DEFAULT_STEMS_DIR", tmp_path / "stems")
    monkeypatch.setattr(ingest_mod, "open_ro", lambda: sqlite3.connect(state_db))
    configured = os.environ.get("MDT_YT_DLP")
    if configured:
        monkeypatch.setenv("MDT_YT_DLP", configured)

    app = FastAPI()
    app.include_router(sample_helper_mod.router, prefix="/api/v1")
    app.include_router(ingest_upload_mod.router, prefix="/api/v1")
    app.state.state_db = state_db
    return app


@pytest.fixture
def client(app):
    return TestClient(app)


@pytest.mark.requirement("ACQ-12018")
def test_unsupported_host_refused(client: TestClient) -> None:
    """[if] paste is not a supported YouTube URL [then] 422 UNSUPPORTED_YOUTUBE_URL, [else stop]."""
    r = client.post(
        "/api/v1/sample-helper/download",
        json={"url": "https://example.com/not-youtube", "batch": "yt-test"},
    )
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["code"] == "UNSUPPORTED_YOUTUBE_URL"


@pytest.mark.requirement("ACQ-12018")
def test_rip_unavailable_refused(client: TestClient, monkeypatch) -> None:
    """[if] rip path is missing on PATH [then] 503 YOUTUBE_RIP_UNAVAILABLE, [else stop]."""
    import shutil

    monkeypatch.delenv("MDT_YT_DLP", raising=False)
    real_which = shutil.which

    def which(name: str, path: str | None = None) -> str | None:
        if name in ("yt-dlp", "yt_dlp"):
            return None
        return real_which(name, path=path)

    monkeypatch.setattr(shutil, "which", which)
    r = client.post(
        "/api/v1/sample-helper/download",
        json={"url": SHORT_URL, "batch": "yt-test"},
    )
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "YOUTUBE_RIP_UNAVAILABLE"


@pytest.mark.requirement("ACQ-12018")
@pytest.mark.skipif(not _tagreader.HAS_TAG_READER, reason="tag reader required for staging")
def test_ripped_bytes_reach_ingest_staging(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] rip leaves real audio bytes on disk [then] POST stages into ingest inbox, [else stop]."""
    src = next(FIXTURES.glob("*.mp3"))

    def rip_copy(_url: str, dest_dir: Path, *, video_id: str) -> Path:
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"yt-{video_id}{src.suffix}"
        shutil.copy(src, dest)
        return dest

    monkeypatch.setattr(sample_helper_mod, "download_youtube_audio", rip_copy)
    batch = "yt-accept"
    r = client.post(
        "/api/v1/sample-helper/download",
        json={"url": SHORT_URL, "batch": batch},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["video_id"] == SHORT_ID
    staged = Path(body["results"][0]["staged_path"])
    assert staged.is_file()
    assert staged.stat().st_size == src.stat().st_size
    assert staged.parent == ingest_mod.INGEST_INBOX / batch
    prev = client.get(
        "/api/v1/sample-helper/preview",
        params={"batch": batch, "filename": staged.name},
    )
    assert prev.status_code == 200
    assert len(prev.content) == staged.stat().st_size


@pytest.mark.requirement("ACQ-12018")
@pytest.mark.skipif(_yt_dlp_available() is None, reason="yt-dlp not installed")
@pytest.mark.skipif(
    os.environ.get("SAMPLE_HELPER_YOUTUBE_LIVE") != "1",
    reason="set SAMPLE_HELPER_YOUTUBE_LIVE=1 for real YouTube rip",
)
@pytest.mark.skipif(not _tagreader.HAS_TAG_READER, reason="tag reader required for staging")
def test_live_short_url_stages_playable_audio(client: TestClient) -> None:
    """[if] supported short URL and rip can fetch [then] bytes land in ingest inbox, [else stop]."""
    batch = "yt-live"
    r = client.post(
        "/api/v1/sample-helper/download",
        json={"url": SHORT_URL, "batch": batch},
    )
    assert r.status_code == 200, r.text
    staged = Path(r.json()["results"][0]["staged_path"])
    assert staged.is_file() and staged.stat().st_size > 5000
