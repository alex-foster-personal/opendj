"""Local embedded-artwork resize cases for the rb-assets artwork endpoint.

[if] local embedded artwork is requested at size s or m [then] it is resized, cached, or left un-upscaled as specified, [else stop].

Split from ``test_rb_assets.py``: LIBM-190 downscale, no-upscale, cache, and
PNG-alpha flatten onto slate.
"""

from __future__ import annotations

import io
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from apps.adapters.rekordbox import config as rb_config
from apps.shared import artwork_resize, audio_files
from apps.shared.audio_files import MAX_EMBEDDED_ARTWORK_BYTES
from apps.shared.state import db as state_db
from apps.webui.server.routes.rb_assets import router
from apps.webui.server.sqlite_backend import make_backend
from tests.rb_assets_support import _AVAILABLE_TRACK_FIXTURE
from tests.support.embed_picture import with_id3_apic

pytestmark = [pytest.mark.requirement("CAT-05"), pytest.mark.rb_parity]


# ----- /artwork local resize (#9420) ------------------------------------------


def _insert_resize_track(path: Path, stable_id: str, track_file: Path) -> None:
    conn = state_db.open_rw(path)
    try:
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, duration_ms, "
            "file_path, created_at, updated_at) "
            "VALUES (?, 'inferred', ?, ?, '2026-01-01', '2026-01-01')",
            (stable_id, 240_000, str(track_file)),
        )
        conn.commit()
    finally:
        conn.close()


def _jpeg_gradient(w: int, h: int) -> bytes:
    grad = Image.linear_gradient("L").resize((w, h), Image.Resampling.LANCZOS)
    rgb = Image.merge("RGB", (grad, grad, grad))
    buf = io.BytesIO()
    rgb.save(buf, "JPEG", quality=90, optimize=True)
    data = buf.getvalue()
    assert len(data) <= MAX_EMBEDDED_ARTWORK_BYTES
    return data


@contextmanager
def _resize_test_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    track_files: dict[str, Path],
) -> Iterator[TestClient]:
    state_path = tmp_path / "state.db"
    for sid, tpath in track_files.items():
        _insert_resize_track(state_path, sid, tpath)
    monkeypatch.setattr(rb_config, "STATE_DB", state_path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent.db")
    app = FastAPI()
    app.state.backend = make_backend(state_path)
    app.include_router(router, prefix="/api/v1")
    with TestClient(app) as client:
        yield client


RESIZE_SID_SQUARE = "a1" * 20
RESIZE_SID_WIDE = "b2" * 20
RESIZE_SID_SMALL = "c3" * 20
RESIZE_SID_CACHE = "d4" * 20
RESIZE_SID_PNG = "e5" * 20


@pytest.fixture
def resize_track_square(tmp_path: Path) -> Path:
    raw = _AVAILABLE_TRACK_FIXTURE.read_bytes()
    jpg = _jpeg_gradient(2000, 2000)
    dst = tmp_path / "square.mp3"
    dst.write_bytes(with_id3_apic(raw, jpg))
    return dst


@pytest.fixture
def resize_track_wide(tmp_path: Path) -> Path:
    raw = _AVAILABLE_TRACK_FIXTURE.read_bytes()
    jpg = _jpeg_gradient(2000, 1000)
    dst = tmp_path / "wide.mp3"
    dst.write_bytes(with_id3_apic(raw, jpg))
    return dst


@pytest.fixture
def resize_track_small_jpeg(tmp_path: Path) -> Path:
    raw = _AVAILABLE_TRACK_FIXTURE.read_bytes()
    small = Image.new("RGB", (60, 60), (200, 100, 50))
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=95)
    jpg60 = buf.getvalue()
    dst = tmp_path / "small60.mp3"
    dst.write_bytes(with_id3_apic(raw, jpg60))
    return dst


@pytest.fixture
def resize_track_png_alpha(tmp_path: Path) -> Path:
    raw = _AVAILABLE_TRACK_FIXTURE.read_bytes()
    img = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle((160, 160, 240, 240), fill=(255, 0, 0, 255))
    pbuf = io.BytesIO()
    img.save(pbuf, "PNG")
    dst = tmp_path / "pngalpha.mp3"
    dst.write_bytes(with_id3_apic(raw, pbuf.getvalue(), mime="image/png"))
    return dst


@pytest.mark.requirement("LIBM-190")
def test_local_artwork_resized_to_s_and_m(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    resize_track_square: Path,
    resize_track_wide: Path,
) -> None:
    embedded = audio_files.read_embedded_artwork(resize_track_square)
    assert embedded is not None
    jpg_src, _mime = embedded
    client_ctx = _resize_test_client(
        tmp_path,
        monkeypatch,
        track_files={
            RESIZE_SID_SQUARE: resize_track_square,
            RESIZE_SID_WIDE: resize_track_wide,
        },
    )
    with client_ctx as client:
        r_s = client.get(f"/api/v1/tracks/{RESIZE_SID_SQUARE}/artwork", params={"size": "s"})
        assert r_s.status_code == 200
        assert r_s.headers["content-type"] == "image/jpeg"
        assert len(r_s.content) < 15 * 1024
        im_s = Image.open(io.BytesIO(r_s.content))
        assert max(im_s.size) == 80

        r_m = client.get(f"/api/v1/tracks/{RESIZE_SID_SQUARE}/artwork", params={"size": "m"})
        assert r_m.status_code == 200
        assert r_m.headers["content-type"] == "image/jpeg"
        im_m = Image.open(io.BytesIO(r_m.content))
        assert max(im_m.size) == 240

        r_o = client.get(f"/api/v1/tracks/{RESIZE_SID_SQUARE}/artwork", params={"size": "orig"})
        assert r_o.status_code == 200
        assert r_o.content == jpg_src

        r_w = client.get(f"/api/v1/tracks/{RESIZE_SID_WIDE}/artwork", params={"size": "s"})
        assert r_w.status_code == 200
        im_w = Image.open(io.BytesIO(r_w.content))
        assert im_w.size == (80, 40)


@pytest.mark.requirement("LIBM-190")
def test_local_artwork_never_upscaled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    resize_track_small_jpeg: Path,
) -> None:
    embedded = audio_files.read_embedded_artwork(resize_track_small_jpeg)
    assert embedded is not None
    jpg60, _m = embedded

    client_ctx = _resize_test_client(
        tmp_path,
        monkeypatch,
        track_files={RESIZE_SID_SMALL: resize_track_small_jpeg},
    )
    with client_ctx as client:
        r = client.get(f"/api/v1/tracks/{RESIZE_SID_SMALL}/artwork", params={"size": "s"})
        assert r.status_code == 200
        assert r.content == jpg60
        im = Image.open(io.BytesIO(r.content))
        assert im.size == (60, 60)


@pytest.mark.requirement("LIBM-190")
def test_local_artwork_second_request_served_from_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    resize_track_square: Path,
) -> None:
    orig_read = audio_files.read_embedded_artwork
    calls: list[int] = []

    def counting(path: Path) -> Any:
        calls.append(1)
        return orig_read(path)

    monkeypatch.setattr(audio_files, "read_embedded_artwork", counting)
    client_ctx = _resize_test_client(
        tmp_path,
        monkeypatch,
        track_files={RESIZE_SID_CACHE: resize_track_square},
    )
    with client_ctx as client:
        url = f"/api/v1/tracks/{RESIZE_SID_CACHE}/artwork"
        first = client.get(url, params={"size": "s"})
        assert first.status_code == 200
        assert len(calls) == 1
        second = client.get(url, params={"size": "s"})
        assert second.status_code == 200
        assert first.content == second.content
        assert first.headers["etag"] == second.headers["etag"]
        assert len(calls) == 1

        cache_dir = tmp_path / artwork_resize.CACHE_DIR_NAME
        assert any(p.name.endswith("-s.jpg") for p in cache_dir.glob("*-s.jpg"))

        third = client.get(url, params={"size": "m"})
        assert third.status_code == 200
        assert len(calls) == 2


@pytest.mark.requirement("LIBM-190")
def test_local_artwork_png_alpha_flattened_onto_slate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    resize_track_png_alpha: Path,
) -> None:
    client_ctx = _resize_test_client(
        tmp_path,
        monkeypatch,
        track_files={RESIZE_SID_PNG: resize_track_png_alpha},
    )
    with client_ctx as client:
        url = f"/api/v1/tracks/{RESIZE_SID_PNG}/artwork"
        got = client.get(url, params={"size": "s"})
        assert got.status_code == 200
        assert got.headers["content-type"] == "image/jpeg"
        assert got.content[:2] == b"\xff\xd8"
        im = Image.open(io.BytesIO(got.content)).convert("RGB")
        corner = im.getpixel((0, 0))
        slate = artwork_resize.SLATE_RGB
        assert all(abs(corner[i] - slate[i]) <= 6 for i in range(3))
        assert corner != (0, 0, 0)

        etag = got.headers["etag"]
        reval = client.get(url, params={"size": "s"}, headers={"If-None-Match": etag})
        assert reval.status_code == 304
        assert reval.headers["cache-control"] == "public, max-age=86400"
