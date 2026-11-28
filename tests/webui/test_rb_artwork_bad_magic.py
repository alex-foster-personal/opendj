"""GET /artwork never serves embedded bytes that do not match their declared MIME.

[if] an unmapped local track's APIC declares an allowed MIME but carries another format's bytes [then] /artwork 404s ARTWORK_NOT_FOUND and rb-meta reports no artwork, [else stop].

Same app and MP3 fixture setup as ``test_rb_artwork_local_track.py``; each
case writes its own copy of the fixture into ``tmp_path``.
"""

from __future__ import annotations

import io
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from apps.adapters.rekordbox import config as rb_config
from apps.shared.state import db as state_db
from apps.webui.server.routes.rb_assets import router
from apps.webui.server.sqlite_backend import make_backend
from tests.support.embed_picture import with_id3_apic

pytestmark = [
    pytest.mark.requirement("CAT-05"),
    pytest.mark.rb_parity,
]

SID = "ab" * 20
DURATION_MS = 240_000
FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "phase7-dedup"


def _real_jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (40, 80, 120)).save(buf, "JPEG", quality=90)
    return buf.getvalue()


JPEG_BYTES = _real_jpeg()
HTML_BYTES = b"<html><script>alert('artwork')</script></html>"
WAVE_BYTES = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"W" * 64

MISMATCHED = [
    pytest.param("image/png", JPEG_BYTES, id="png-declared-jpeg-bytes"),
    pytest.param("image/jpeg", HTML_BYTES, id="jpeg-declared-html-bytes"),
    pytest.param("image/webp", WAVE_BYTES, id="webp-declared-riff-wave-bytes"),
]


def _insert_local_track(path: Path, stable_id: str, file_path: str) -> None:
    conn = state_db.open_rw(path)
    try:
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, duration_ms, "
            "file_path, created_at, updated_at) "
            "VALUES (?, 'inferred', ?, ?, '2026-01-01', '2026-01-01')",
            (stable_id, DURATION_MS, file_path),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def client_for(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[str, bytes], TestClient]]:
    clients: list[TestClient] = []

    def _make(mime: str, image: bytes) -> TestClient:
        track = tmp_path / "embedded.mp3"
        raw = (FIXTURE_ROOT / "src-320.mp3").read_bytes()
        track.write_bytes(with_id3_apic(raw, image, mime=mime))
        state_path = tmp_path / "state.db"
        _insert_local_track(state_path, SID, str(track))
        monkeypatch.setattr(rb_config, "STATE_DB", state_path)
        monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent.db")
        app = FastAPI()
        app.state.backend = make_backend(state_path)
        app.include_router(router, prefix="/api/v1")
        test_client = TestClient(app)
        test_client.__enter__()
        clients.append(test_client)
        return test_client

    yield _make
    for test_client in clients:
        test_client.__exit__(None, None, None)


@pytest.mark.parametrize(("mime", "image"), MISMATCHED)
def test_mismatched_magic_404s_and_serves_no_embedded_bytes(
    client_for: Callable[[str, bytes], TestClient], mime: str, image: bytes
) -> None:
    """[if] the APIC MIME is allowed but the bytes are another format's [then] /artwork 404s ARTWORK_NOT_FOUND with none of the bytes, [else stop]."""
    resp = client_for(mime, image).get(f"/api/v1/tracks/{SID}/artwork")
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"]["code"] == "ARTWORK_NOT_FOUND"
    assert image not in resp.content
    assert image[:12] not in resp.content


@pytest.mark.parametrize(("mime", "image"), MISMATCHED)
def test_mismatched_magic_is_not_advertised_in_rb_meta(
    client_for: Callable[[str, bytes], TestClient], mime: str, image: bytes
) -> None:
    """[if] the APIC MIME does not match its bytes [then] rb-meta reports artwork_available false, [else stop]."""
    resp = client_for(mime, image).get(f"/api/v1/tracks/{SID}/rb-meta")
    assert resp.status_code == 200, resp.text
    assert resp.json()["artwork_available"] is False


def test_real_jpeg_declared_jpeg_is_served(
    client_for: Callable[[str, bytes], TestClient],
) -> None:
    """[if] the APIC declares image/jpeg with real JPEG bytes [then] /artwork answers 200 image/jpeg, [else stop]."""
    resp = client_for("image/jpeg", JPEG_BYTES).get(f"/api/v1/tracks/{SID}/artwork")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "image/jpeg"
    assert resp.content == JPEG_BYTES
