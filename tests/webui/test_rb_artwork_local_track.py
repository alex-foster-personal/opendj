"""GET /artwork for a locally imported track (no rekordbox vendor mapping).

Cloud-buildable: synthetic state.db in tmp_path, no private-path-redacted
needed -- same pattern as ``tests/webui/test_rb_meta_local_track.py``. Before
this (PARITY-TODO.md line 137), ``/artwork`` 404'd VENDOR_MAPPING_NOT_FOUND
for every unmapped row even when the file itself carries a real embedded
cover. It now falls back to reading that embedded tag directly, mirroring
the existing ``/anlz`` and ``/rb-meta`` VENDOR_MAPPING_NOT_FOUND fallbacks.

A real MP3 fixture gets an ID3v2.3 APIC tag prepended with the stdlib
helper in ``tests/support/embed_picture.py``. The product does not depend
on mutagen.

Regression one-liners:
  - if /artwork 404s for an unmapped track with real embedded art then broken
  - if /artwork serves anything but the real embedded jpeg bytes then broken
  - if /artwork omits a byte-derived ETag or ignores If-None-Match then broken
  - if /artwork still 404s ARTWORK_NOT_FOUND for an unmapped track with NO embedded art then broken
  - if rb-meta.artwork_available stays False once embedded art exists then broken
  - if an embedded picture exceeds the response memory limit then /artwork
    404s and rb-meta reports it unavailable then broken
  - if a genuinely unknown stable_id stops 404ing TRACK_NOT_FOUND then broken

The reader-unavailable path lives in ``test_rb_artwork_reader_unavailable.py``.
"""

from __future__ import annotations

import hashlib
import io
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from apps.adapters.rekordbox import config as rb_config
from apps.shared import audio_files
from apps.shared.state import db as state_db
from apps.webui.server.routes.rb_assets import router
from apps.webui.server.sqlite_backend import make_backend
from tests.fixtures.conftest import resolve_required_fixture
from tests.support.embed_picture import with_id3_apic

pytestmark = [
    pytest.mark.requirement("CAT-05"),
    pytest.mark.rb_parity,
]

WITH_ART_SID = "e" * 40
SMALL_ART_SID = "1f" * 20
NO_ART_SID = "f" * 40
UNKNOWN_SID = "0" * 40
DURATION_MS = 240_000

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "phase7-dedup"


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


@pytest.fixture(scope="module")
def jpeg_bytes() -> bytes:
    """Real JPEG from the rekordbox USB export fixtures, not synthesised.

    Routes through resolve_required_fixture() (rather than a hard-coded repo
    path) so this CAT-05 acceptance test keeps finding the fixture, and keeps
    refusing to silently skip, once the in-repo directory leaves and only
    ``rb-usb-export.extern`` remains (PR #718).
    """
    root = resolve_required_fixture("rb-usb-export")
    artwork_jpeg = root / "PIONEER" / "Artwork" / "00009" / "a169.jpg"
    data = artwork_jpeg.read_bytes()
    assert data[:2] == b"\xff\xd8"
    return data


@pytest.fixture
def track_with_art(tmp_path: Path, jpeg_bytes: bytes) -> Path:
    dst = tmp_path / "has art.mp3"
    raw = (FIXTURE_ROOT / "src-320.mp3").read_bytes()
    dst.write_bytes(with_id3_apic(raw, jpeg_bytes))
    return dst


@pytest.fixture
def track_without_art(tmp_path: Path) -> Path:
    dst = tmp_path / "no art.mp3"
    shutil.copy2(FIXTURE_ROOT / "src-320.mp3", dst)
    return dst


@pytest.fixture
def track_with_small_embedded(tmp_path: Path) -> Path:
    dst = tmp_path / "small embedded.mp3"
    raw = (FIXTURE_ROOT / "src-320.mp3").read_bytes()
    small = Image.new("RGB", (32, 32), (11, 22, 33))
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=95)
    dst.write_bytes(with_id3_apic(raw, buf.getvalue()))
    return dst


@pytest.fixture
def client(
    tmp_path: Path,
    track_with_art: Path,
    track_with_small_embedded: Path,
    track_without_art: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    state_path = tmp_path / "state.db"
    _insert_local_track(state_path, WITH_ART_SID, str(track_with_art))
    _insert_local_track(state_path, SMALL_ART_SID, str(track_with_small_embedded))
    _insert_local_track(state_path, NO_ART_SID, str(track_without_art))
    monkeypatch.setattr(rb_config, "STATE_DB", state_path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent.db")

    app = FastAPI()
    app.state.backend = make_backend(state_path)
    app.include_router(router, prefix="/api/v1")
    with TestClient(app) as test_client:
        yield test_client


def test_serves_real_embedded_jpeg_bytes(client: TestClient, jpeg_bytes: bytes) -> None:
    resp = client.get(f"/api/v1/tracks/{WITH_ART_SID}/artwork")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "image/jpeg"
    assert resp.content == jpeg_bytes


def test_embedded_artwork_is_revalidatable(client: TestClient, jpeg_bytes: bytes) -> None:
    first = client.get(f"/api/v1/tracks/{WITH_ART_SID}/artwork")
    assert first.status_code == 200, first.text
    etag = first.headers["etag"]
    assert etag == f'"{hashlib.sha256(jpeg_bytes).hexdigest()}"'

    revalidated = client.get(
        f"/api/v1/tracks/{WITH_ART_SID}/artwork",
        headers={"If-None-Match": etag},
    )

    assert revalidated.status_code == 304
    assert revalidated.headers["etag"] == etag
    assert revalidated.headers["cache-control"] == "public, max-age=86400"
    assert revalidated.content == b""

    wildcard = client.get(
        f"/api/v1/tracks/{WITH_ART_SID}/artwork",
        headers={"If-None-Match": "*"},
    )
    assert wildcard.status_code == 304

    changed = client.get(
        f"/api/v1/tracks/{WITH_ART_SID}/artwork",
        headers={"If-None-Match": '"different-artwork"'},
    )
    assert changed.status_code == 200
    assert changed.content == jpeg_bytes


def test_size_orig_returns_embedded_bytes_unchanged(client: TestClient, jpeg_bytes: bytes) -> None:
    resp = client.get(f"/api/v1/tracks/{WITH_ART_SID}/artwork", params={"size": "orig"})
    assert resp.status_code == 200
    assert resp.content == jpeg_bytes


def test_size_s_and_m_passthrough_small_embedded_jpeg(
    client: TestClient, track_with_small_embedded: Path,
) -> None:
    embedded = audio_files.read_embedded_artwork(track_with_small_embedded)
    assert embedded is not None
    source_jpg, _mime = embedded
    src_edge = max(Image.open(io.BytesIO(source_jpg)).size)
    assert src_edge < 80
    for size in "s", "m":
        resp = client.get(f"/api/v1/tracks/{SMALL_ART_SID}/artwork", params={"size": size})
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/jpeg"
        assert resp.content == source_jpg
        im = Image.open(io.BytesIO(resp.content))
        assert max(im.size) == src_edge


def test_404s_artwork_not_found_when_no_embedded_art(client: TestClient) -> None:
    resp = client.get(f"/api/v1/tracks/{NO_ART_SID}/artwork")
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "ARTWORK_NOT_FOUND"


def test_unknown_stable_id_still_404s_track_not_found(client: TestClient) -> None:
    resp = client.get(f"/api/v1/tracks/{UNKNOWN_SID}/artwork")
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "TRACK_NOT_FOUND"


def test_rb_meta_artwork_available_true_once_embedded_art_exists(
    client: TestClient,
) -> None:
    resp = client.get(f"/api/v1/tracks/{WITH_ART_SID}/rb-meta")
    assert resp.status_code == 200, resp.text
    assert resp.json()["artwork_available"] is True


def test_rb_meta_artwork_available_false_without_embedded_art(
    client: TestClient,
) -> None:
    resp = client.get(f"/api/v1/tracks/{NO_ART_SID}/rb-meta")
    assert resp.status_code == 200, resp.text
    assert resp.json()["artwork_available"] is False


def test_oversized_embedded_artwork_is_not_served_or_advertised(
    client: TestClient, track_with_art: Path, jpeg_bytes: bytes
) -> None:
    """The route and rb-meta share the embedded-artwork size ceiling."""
    raw = (FIXTURE_ROOT / "src-320.mp3").read_bytes()
    track_with_art.write_bytes(
        with_id3_apic(
            raw,
            jpeg_bytes + b"\x00" * (4 * 1024 * 1024),
            desc="oversized cover",
        )
    )

    artwork = client.get(f"/api/v1/tracks/{WITH_ART_SID}/artwork")
    assert artwork.status_code == 404
    assert artwork.json()["detail"]["code"] == "ARTWORK_NOT_FOUND"

    meta = client.get(f"/api/v1/tracks/{WITH_ART_SID}/rb-meta")
    assert meta.status_code == 200, meta.text
    assert meta.json()["artwork_available"] is False


# The reader-unavailable case lives in test_rb_artwork_reader_unavailable.py.
# caught this live on PR #773 (P1/BLOCKING).
