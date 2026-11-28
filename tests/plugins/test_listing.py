"""PLUG-6522k: every store entry carries a problem-first listing with pinned screenshots.

[if] a listing lacks a problem, bullet or screenshot, or an image breaks its pin [then] it is refused, [else stop].

Each refusal has a control: the unmodified listing parses, so a test cannot
pass because the base listing was already broken.
"""

from __future__ import annotations

import copy
import struct
import sys
import zlib
from pathlib import Path

import pytest

from apps.plugins.catalog import CatalogCache, CatalogError, read_channel, read_screenshot
from apps.plugins.listing import ListingError, image_size, listing_from_dict, sniff_media_type
from tests.plugins.plugin_kit import (
    BASE,
    LocalStore,
    listing_for,
    module_plugin,
    png_bytes,
    restore_apps_path,  # noqa: F401  (autouse fixture)
    symlink_or_skip,
)

pytestmark = pytest.mark.requirement("PLUG-6522k")

PID = "opendj.test-mod"


def test_the_base_listing_parses_problem_first() -> None:
    raw, _ = listing_for(PID, shots=2)
    listing = listing_from_dict(raw, PID)
    assert listing.problem and listing.you_can and len(listing.screenshots) == 2
    assert [s.theme for s in listing.screenshots] == ["dark", "light"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda r: r.update(problem="  "), "'problem' must be non-blank"),
        (lambda r: r.update(you_can=[]), "'you_can' needs 1 to 10"),
        (lambda r: r.update(screenshots=[]), "1 to 8 screenshots"),
        (lambda r: r.pop("limits"), "missing \\['limits'\\]"),
        (lambda r: r.update(status="alpha"), "'status' must be one of"),
        (lambda r: r.update(tagline="x" * 81), "'tagline' is 81 characters"),
    ],
)
def test_a_listing_missing_what_the_store_shows_is_refused(change, message: str) -> None:
    raw, _ = listing_for(PID)
    listing_from_dict(copy.deepcopy(raw), PID)  # control
    change(raw)
    with pytest.raises(ListingError, match=message):
        listing_from_dict(raw, PID)


@pytest.mark.parametrize(
    "path",
    [
        "media/opendj.other/{sha}.png",
        "media/opendj.test-mod/../x/{sha}.png",
        "media/opendj.test-mod/{sha}.svg",
        "media/opendj.test-mod/{other}.png",
    ],
)
def test_a_screenshot_must_live_at_its_own_pinned_path(path: str) -> None:
    raw, _ = listing_for(PID)
    shot = raw["screenshots"][0]
    shot["path"] = path.format(sha=shot["sha256"], other="0" * 64)
    with pytest.raises(ListingError, match=r"must be media/opendj\.test-mod/<sha256>"):
        listing_from_dict(raw, PID)


def test_an_experiment_is_listed_only_in_labs(tmp_path: Path) -> None:
    store = LocalStore()
    plugin = module_plugin()
    plugin.listing["status"] = "experiment"
    store.publish("stable", [plugin])
    read = read_channel("stable", CatalogCache(tmp_path), fetch=store.fetch, base_url=BASE, trusted=store.trusted)
    assert read.catalog is None and read.fault is not None
    assert "an experiment is listed only in labs" in str(read.fault)
    labs = module_plugin(channel="labs")
    labs.listing["status"] = "experiment"
    store.publish("labs", [labs])
    ok = read_channel("labs", CatalogCache(tmp_path), fetch=store.fetch, base_url=BASE, trusted=store.trusted)
    assert ok.catalog is not None  # control: the same listing is fine in labs


def _shot(tmp_path: Path):
    store = LocalStore()
    plugin = module_plugin()
    store.publish("stable", [plugin])
    read = read_channel("stable", CatalogCache(tmp_path / "c"), fetch=store.fetch, base_url=BASE, trusted=store.trusted)
    assert read.catalog is not None
    entry = read.catalog.find(PID)
    assert entry is not None
    return store, plugin, entry.listing.screenshots[0]


def test_a_screenshot_is_served_only_when_it_matches_its_pin(tmp_path: Path) -> None:
    store, plugin, shot = _shot(tmp_path)
    media = tmp_path / "media"
    assert read_screenshot(shot, media, fetch=store.fetch, base_url=BASE) == plugin.media[shot.path]
    store.blobs[f"{BASE}/{shot.path}"] = png_bytes(shade=200)  # the host swaps the image
    (media / f"{shot.sha256}.png").unlink()
    with pytest.raises(CatalogError, match="does not match its signed sha256"):
        read_screenshot(shot, media, fetch=store.fetch, base_url=BASE)


def test_a_tampered_cached_screenshot_is_refetched_not_served(tmp_path: Path) -> None:
    store, plugin, shot = _shot(tmp_path)
    media = tmp_path / "media"
    read_screenshot(shot, media, fetch=store.fetch, base_url=BASE)
    (media / f"{shot.sha256}.png").write_bytes(b"tampered")
    assert read_screenshot(shot, media, fetch=store.fetch, base_url=BASE) == plugin.media[shot.path]


def test_bytes_that_are_not_the_named_image_type_are_refused(tmp_path: Path) -> None:
    store, _, shot = _shot(tmp_path)
    fake = b"<svg onload='x'></svg>".ljust(shot.size, b" ")
    from apps.plugins.installer import sha256_hex

    forged = shot.__class__(**{**shot.to_wire(), "sha256": sha256_hex(fake)})
    store.blobs[f"{BASE}/{forged.path}"] = fake
    with pytest.raises(CatalogError, match="is not the image/png"):
        read_screenshot(forged, tmp_path / "media", fetch=store.fetch, base_url=BASE)


def test_image_size_reads_png_headers_and_refuses_other_bytes() -> None:
    assert image_size(png_bytes(width=9, height=2)) == (9, 2)
    with pytest.raises(ListingError, match="PNG or WebP"):
        image_size(b"GIF89a....")


def test_concurrent_reads_of_one_screenshot_all_succeed(tmp_path: Path) -> None:
    """The store page loads one image from several cards at once (found live on PR #6522)."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    store, plugin, shot = _shot(tmp_path)
    media = tmp_path / "media"
    together = threading.Barrier(8)

    def fetch_together(url: str, *, max_bytes: int = 1 << 30) -> bytes:
        together.wait(timeout=5)  # every reader misses the cache, then all write at once
        return store.fetch(url, max_bytes=max_bytes)

    with ThreadPoolExecutor(max_workers=8) as pool:
        got = list(pool.map(lambda _: read_screenshot(shot, media, fetch=fetch_together, base_url=BASE), range(8)))
    assert all(data == plugin.media[shot.path] for data in got)
    assert [p.name for p in media.iterdir()] == [f"{shot.sha256}.png"]  # no temp files left behind


@pytest.mark.parametrize("link", ["none", "media", "catalog", "file"])
def test_screenshots_are_never_cached_through_a_link(tmp_path: Path, link: str) -> None:
    """A planted media link would read and write outside the plugins tree (Codex on PR #6522)."""
    store, plugin, shot = _shot(tmp_path)
    catalog = tmp_path / "plugins" / "catalog"
    media = catalog / "media"
    outside = tmp_path / "outside"
    outside.mkdir()
    if link == "catalog":
        catalog.parent.mkdir(parents=True)
        symlink_or_skip(catalog, outside, target_is_directory=True)
    elif link == "media":
        catalog.mkdir(parents=True)
        symlink_or_skip(media, outside, target_is_directory=True)
    elif link == "file":
        media.mkdir(parents=True)
        symlink_or_skip((media / f"{shot.sha256}.png"), outside / "shot.png")
    if link == "none":  # control
        assert read_screenshot(shot, media, fetch=store.fetch, base_url=BASE) == plugin.media[shot.path]
        return
    with pytest.raises(CatalogError) as caught:
        read_screenshot(shot, media, fetch=store.fetch, base_url=BASE)
    assert caught.value.code == "unsafe-cache"
    assert list(outside.iterdir()) == []


def _webp(payload: bytes = b"\x2f" + b"\x00" * 9, kind: bytes = b"VP8L") -> bytes:
    chunk = kind + len(payload).to_bytes(4, "little") + payload + b"\x00" * (len(payload) % 2)
    return b"RIFF" + (4 + len(chunk)).to_bytes(4, "little") + b"WEBP" + chunk


@pytest.mark.parametrize(
    ("kind", "whole", "signed_at"),
    [
        (b"VP8X", b"\x00" * 4 + (6).to_bytes(3, "little") + (2).to_bytes(3, "little"), None),
        (b"VP8L", b"\x2f" + (6 | (2 << 14)).to_bytes(4, "little"), 0),
        (b"VP8 ", b"\x00" * 3 + b"\x9d\x01\x2a" + (7).to_bytes(2, "little") + (3).to_bytes(2, "little"), 3),
    ],
)
def test_a_webp_with_a_truncated_or_unsigned_header_is_refused(
    kind: bytes, whole: bytes, signed_at: int | None
) -> None:
    """A RIFF-valid WebP whose first chunk was cut short read as a plausible 1x1 image (Codex on PR #6522)."""
    assert image_size(_webp(whole, kind)) == (7, 3)  # control: a whole header reads its real size
    unsigned = b"" if signed_at is None else whole[:signed_at] + b"\x00" + whole[signed_at + 1 :]
    for damaged in (whole[:-1], unsigned):
        with pytest.raises(ListingError, match="truncated or damaged"):
            image_size(_webp(damaged, kind))


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (png_bytes()[:40], "runs past the end|ends inside"),  # cut after the header fields
        (png_bytes()[:-12], "IEND last"),  # IEND dropped
        (png_bytes()[:-1] + b"\x00", "fails its CRC"),  # IEND CRC broken
        (png_bytes() + b"tail", "bytes after IEND"),  # bytes after IEND
        (_webp()[:-3], "RIFF size"),  # truncated WebP
    ],
)
def test_a_screenshot_must_be_a_whole_image(data: bytes, message: str) -> None:
    """A truncated PNG passed the header read and the client's sniff, then failed to render (Codex on PR #6522)."""
    assert image_size(png_bytes(width=9, height=2)) == (9, 2)  # control: a whole PNG
    assert sniff_media_type(_webp()) == "image/webp"
    image_size(_webp())  # control: a whole WebP
    with pytest.raises(ListingError, match=message):
        image_size(data)


def _png_with(ihdr: bytes, idat: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def test_a_png_that_inflates_past_its_size_is_refused_before_it_is_held() -> None:
    """A tiny IDAT that inflates to hundreds of MB was decompressed whole before any check (Codex on PR #6522)."""
    ihdr = struct.pack(">IIBBBBB", 4, 3, 8, 0, 0, 0, 0)
    exact = b"".join(b"\x00" + b"\x28" * 4 for _ in range(3))
    assert image_size(_png_with(ihdr, zlib.compress(exact))) == (4, 3)  # control: exactly the raw size
    interlaced = struct.pack(">IIBBBBB", 4, 3, 8, 0, 0, 0, 1)
    assert image_size(_png_with(interlaced, zlib.compress(b"\x00" * 20))) == (4, 3)  # control: Adam7 overhead fits
    bomb = zlib.compress(b"\x00" * (64 << 20), 9)
    assert len(bomb) < 100_000
    with pytest.raises(ListingError, match="inflates past the 15 bytes"):
        image_size(_png_with(ihdr, bomb))
    with pytest.raises(ListingError, match="inflates past"):
        image_size(_png_with(ihdr, zlib.compress(exact + b"\x00")))  # one byte over
    with pytest.raises(ListingError, match="13 bytes"):
        image_size(_png_with(ihdr + b"\x00", zlib.compress(exact)))


_SHOT_CAPPED = """
import os, resource, sys
from pathlib import Path
from apps.plugins.catalog import read_screenshot
from tests.plugins.plugin_kit import _store_server
from tests.plugins.test_listing import BASE, _shot
os.environ.update(SSL_CERT_FILE=str(_store_server().cert), NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
tmp = Path(sys.argv[1])
store, plugin, shot = _shot(tmp)
media = tmp / "media"
read_screenshot(shot, media, fetch=store.fetch, base_url=BASE)
def offline(url, *, max_bytes):
    raise OSError(f"{url} fetched: the cached copy was not served")
fetch = offline  # the real cached copy must be served from disk, not refetched
if sys.argv[3] == "huge":
    fetch = store.fetch
    with (media / f"{shot.sha256}.png").open("r+b") as handle:
        handle.truncate(4 * int(sys.argv[2]))  # far past the address-space limit, without using the disk
limit = int(sys.argv[2])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole cached file now fails
print(read_screenshot(shot, media, fetch=fetch, base_url=BASE) == plugin.media[shot.path])
"""


@pytest.mark.skipif(sys.platform == "win32", reason="RLIMIT_AS is POSIX; Windows has no per-process address cap")
@pytest.mark.parametrize("cached", ["real", "huge"])
def test_an_oversized_cached_screenshot_is_refetched_without_reading_it_whole(tmp_path: Path, cached: str) -> None:
    """A huge (here sparse) cached screenshot was read whole before its hash check (Codex on PR #6522)."""
    import subprocess

    result = subprocess.run(
        [sys.executable, "-c", _SHOT_CAPPED, str(tmp_path), str(1 << 30), cached],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode, result.stdout.strip()) == (0, "True"), result.stderr  # "real" is the control


@pytest.mark.parametrize("fault", ["none", "media-is-a-file", "cached-is-a-folder", "folder-cannot-be-made"])
def test_screenshot_cache_errors_are_named_faults(tmp_path: Path, fault: str) -> None:
    """A media path that was a file, or a cache folder that could not be made, raised OSError: a 500 (Codex on PR #6522)."""
    store, plugin, shot = _shot(tmp_path)
    media = tmp_path / "plugins" / "catalog" / "media"
    if fault == "none":  # control
        assert read_screenshot(shot, media, fetch=store.fetch, base_url=BASE) == plugin.media[shot.path]
        return
    expected = "cache-write-failed" if fault == "folder-cannot-be-made" else "cache-read-failed"
    if fault == "media-is-a-file":
        media.parent.mkdir(parents=True)
        media.write_bytes(b"not a folder")
    elif fault == "cached-is-a-folder":
        (media / f"{shot.sha256}.png").mkdir(parents=True)
    else:
        # The data folder above the cache is a dangling link: the cached file reads as absent,
        # then making the cache folder fails on the real filesystem.
        holder = tmp_path / "data"
        symlink_or_skip(holder, tmp_path / "gone", target_is_directory=True)
        media = holder / "plugins" / "catalog" / "media"
    with pytest.raises(CatalogError) as caught:
        read_screenshot(shot, media, fetch=store.fetch, base_url=BASE)
    assert caught.value.code == expected


def test_a_screenshot_over_the_pixel_limit_is_refused_before_it_is_inflated() -> None:
    """A small PNG within the byte limit could still decode to hundreds of MB (Codex on PR #6522)."""
    from apps.plugins.listing import MAX_SCREENSHOT_PIXELS

    assert MAX_SCREENSHOT_PIXELS == 4096 * 4096
    assert image_size(png_bytes(width=4096, height=4096)) == (4096, 4096)  # control: exactly at the limit
    over = struct.pack(">IIBBBBB", 4097, 4096, 8, 0, 0, 0, 0)
    with pytest.raises(ListingError, match="pixel limit"):
        image_size(_png_with(over, b"not even zlib"))  # refused from the header: nothing is inflated
