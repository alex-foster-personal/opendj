"""The packaging tool writes exactly what the app accepts (PLUG-6522, PLUG-6522b).

[if] the tool packs and signs a plugin [then] the app parses and installs that output, [else stop].
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from apps.plugins.catalog import parse_index
from apps.plugins.installer import install_archive, verify_installed
from scripts import plugin_store
from tests.plugins.plugin_kit import (
    listing_for,
    module_plugin,
    png_bytes,
    restore_apps_path,  # noqa: F401  (autouse fixture)
    symlink_or_skip,
)

pytestmark = [pytest.mark.requirement(r) for r in ("PLUG-6522", "PLUG-6522b", "PLUG-6522k")]


def _new_key(out: Path) -> None:
    """A signing key for tests that only need one. keygen itself is POSIX-only (it refuses on Windows)."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

    out.write_bytes(Ed25519PrivateKey.generate().private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))


@pytest.mark.skipif(os.name != "posix", reason="keygen can only make a private key with POSIX file modes")
def test_keygen_hash_pack_index_round_trip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    key = tmp_path / "store-key.pem"
    assert plugin_store.main(["keygen", "--key-id", "k1", "--out", str(key)]) == 0
    found = re.search(r'"k1": "([^"]+)"', capsys.readouterr().out)
    assert found is not None, "keygen printed no TRUSTED_STORE_KEYS line"
    public = found.group(1)

    src = module_plugin().write_dir(tmp_path / "src")
    manifest = json.loads((src / "opendj-plugin.json").read_text())
    manifest["files"] = {}
    (src / "opendj-plugin.json").write_text(json.dumps(manifest))
    (src / "python/apps/plugtest_mod/__pycache__").mkdir()
    (src / "python/apps/plugtest_mod/__pycache__/x.pyc").write_bytes(b"junk")
    assert plugin_store.main(["hash", str(src)]) == 0
    assert plugin_store.main(["pack", str(src), "--out", str(tmp_path / "dist")]) == 0
    archive = tmp_path / "dist" / "opendj.test-mod-1.0.0.zip"
    listing_dir = tmp_path / "listings" / "opendj.test-mod"
    listing_dir.mkdir(parents=True)
    shot = png_bytes(width=7, height=5)
    (listing_dir / "dark.png").write_bytes(shot)
    listing, _ = listing_for("opendj.test-mod")
    listing["screenshots"] = [{"file": "dark.png", "alt": "The module in the dark skin", "theme": "dark"}]
    (listing_dir / "listing.json").write_text(json.dumps(listing))
    assert (
        plugin_store.main(
            [
                "index",
                "--channel",
                "stable",
                "--key",
                str(key),
                "--key-id",
                "k1",
                "--base-url",
                "https://store.example.test/archives",
                "--listings",
                str(tmp_path / "listings"),
                "--out",
                str(tmp_path / "index"),
                str(archive),
            ]
        )
        == 0
    )

    index = tmp_path / "index"
    catalog = parse_index(
        (index / "stable.json").read_bytes(), (index / "stable.json.sig").read_bytes(), "stable", trusted={"k1": public}
    )
    entry = catalog.find("opendj.test-mod")
    assert entry is not None
    assert entry.archive_url == "https://store.example.test/archives/opendj.test-mod-1.0.0.zip"
    (pinned,) = entry.listing.screenshots
    assert (pinned.width, pinned.height, pinned.size) == (7, 5, len(shot))
    assert (index / pinned.path).read_bytes() == shot  # published next to the index it is signed in
    installed = install_archive(tmp_path / "plugins", archive.read_bytes(), entry)
    verify_installed(tmp_path / "plugins", installed)
    assert not any("__pycache__" in f for f in installed.files)


def test_pack_refuses_a_stale_hash_before_any_archive_exists(tmp_path: Path) -> None:
    """Cleanup unlinked the ZIP while it was still open, which fails on Windows (Codex on PR #6522)."""
    src = module_plugin().write_dir(tmp_path / "src")
    (src / "ui" / "index.js").write_text("changed after hash")
    assert plugin_store.main(["pack", str(src), "--out", str(tmp_path / "dist")]) == 1
    assert not (tmp_path / "dist").exists() or not any((tmp_path / "dist").iterdir())
    assert plugin_store.main(["hash", str(src)]) == 0
    assert plugin_store.main(["pack", str(src), "--out", str(tmp_path / "dist")]) == 0  # control
    assert [p.name for p in (tmp_path / "dist").iterdir()] == ["opendj.test-mod-1.0.0.zip"]


def test_keygen_never_overwrites_a_key(tmp_path: Path) -> None:
    key = tmp_path / "k.pem"
    key.write_text("existing")
    with pytest.raises(SystemExit, match="refusing to overwrite"):
        plugin_store.main(["keygen", "--key-id", "k", "--out", str(key)])
    assert key.read_text() == "existing"


def test_keygen_creates_the_key_owner_only(tmp_path: Path) -> None:
    """Owner-only on every platform: a mode on POSIX, an ACL on Windows (Codex on PR #6522)."""
    from apps.shared import private_files

    key = tmp_path / "k.pem"
    assert plugin_store.cmd_keygen("k", key) == 0
    assert private_files.is_owner_only(key)
    assert isinstance(plugin_store._load_key(key), Ed25519PrivateKey)


def test_index_refuses_a_plugin_with_no_listing(tmp_path: Path) -> None:
    """A store entry without its problem-first listing never reaches an index (PLUG-6522k)."""
    key = tmp_path / "store-key.pem"
    _new_key(key)
    src = module_plugin().write_dir(tmp_path / "src")
    assert plugin_store.main(["pack", str(src), "--out", str(tmp_path / "dist")]) == 0
    (tmp_path / "listings").mkdir()
    with pytest.raises(SystemExit, match="has no store listing"):
        plugin_store.main(
            [
                "index",
                "--channel",
                "stable",
                "--key",
                str(key),
                "--key-id",
                "k1",
                "--base-url",
                "https://store.example.test/archives",
                "--listings",
                str(tmp_path / "listings"),
                "--out",
                str(tmp_path / "index"),
                str(tmp_path / "dist" / "opendj.test-mod-1.0.0.zip"),
            ]
        )
    assert not (tmp_path / "index" / "stable.json").exists()


@pytest.mark.parametrize("command", ["hash", "pack"])
def test_a_symlinked_payload_file_is_never_hashed_or_packed(tmp_path: Path, command: str) -> None:
    """A symlink would publish a file from outside the plugin as signed payload (Codex on PR #6522)."""
    src = module_plugin().write_dir(tmp_path / "src")
    assert plugin_store.main(["hash", str(src)]) == 0  # control: the clean tree hashes
    secret = tmp_path / "outside.txt"
    secret.write_text("not part of the plugin")
    link = src / "ui" / "leak.txt"
    symlink_or_skip(link, secret)
    if command == "pack":
        manifest_path = src / "opendj-plugin.json"
        raw = json.loads(manifest_path.read_text())
        raw["files"]["ui/leak.txt"] = plugin_store.sha256_hex(secret.read_bytes())
        manifest_path.write_text(json.dumps(raw))
    with pytest.raises(SystemExit, match="symlink"):
        plugin_store.main([command, str(src), *(["--out", str(tmp_path / "dist")] if command == "pack" else [])])
    assert not (tmp_path / "dist").exists()  # a refused pack leaves no partial archive


@pytest.mark.parametrize("where", ["inside", "absolute", "climbs-out", "symlink", "symlinked-folder"])
def test_a_screenshot_outside_its_listing_folder_is_never_published(tmp_path: Path, where: str) -> None:
    """The index copied whatever path a listing named into the signed media/ tree (Codex on PR #6522)."""
    key = tmp_path / "store-key.pem"
    _new_key(key)
    src = module_plugin().write_dir(tmp_path / "src")
    assert plugin_store.main(["pack", str(src), "--out", str(tmp_path / "dist")]) == 0
    listing_dir = tmp_path / "listings" / "opendj.test-mod"
    listing_dir.mkdir(parents=True)
    outside = tmp_path / "private.png"
    outside.write_bytes(png_bytes(width=3, height=3))
    (listing_dir / "dark.png").write_bytes(png_bytes(width=7, height=5))
    symlink_or_skip((listing_dir / "leak.png"), outside)
    symlink_or_skip((listing_dir / "shots"), tmp_path, target_is_directory=True)
    file = {
        "inside": "dark.png",
        "absolute": str(outside),
        "climbs-out": "../../private.png",
        "symlink": "leak.png",
        "symlinked-folder": "shots/private.png",
    }[where]
    listing, _ = listing_for("opendj.test-mod")
    listing["screenshots"] = [{"file": file, "alt": "The module", "theme": "dark"}]
    (listing_dir / "listing.json").write_text(json.dumps(listing))
    argv = [
        "index",
        "--channel",
        "stable",
        "--key",
        str(key),
        "--key-id",
        "k1",
        "--base-url",
        "https://store.example.test/archives",
        "--listings",
        str(tmp_path / "listings"),
        "--out",
        str(tmp_path / "index"),
        str(tmp_path / "dist" / "opendj.test-mod-1.0.0.zip"),
    ]
    if where == "inside":
        assert plugin_store.main(argv) == 0  # control: a file in the listing's own folder publishes
        return
    with pytest.raises(SystemExit, match=r"screenshot|symlink"):
        plugin_store.main(argv)
    assert not (tmp_path / "index" / "media").exists()


@pytest.mark.parametrize("name", ["dark.png", "dark.webp"])
def test_a_screenshot_whose_bytes_disagree_with_its_extension_is_never_published(tmp_path: Path, name: str) -> None:
    """A PNG named .webp was signed, then refused by every client as media-mismatch (Codex on PR #6522)."""
    key = tmp_path / "store-key.pem"
    _new_key(key)
    src = module_plugin().write_dir(tmp_path / "src")
    assert plugin_store.main(["pack", str(src), "--out", str(tmp_path / "dist")]) == 0
    listing_dir = tmp_path / "listings" / "opendj.test-mod"
    listing_dir.mkdir(parents=True)
    (listing_dir / name).write_bytes(png_bytes(width=7, height=5))
    listing, _ = listing_for("opendj.test-mod")
    listing["screenshots"] = [{"file": name, "alt": "The module", "theme": "dark"}]
    (listing_dir / "listing.json").write_text(json.dumps(listing))
    argv = [
        "index",
        "--channel",
        "stable",
        "--key",
        str(key),
        "--key-id",
        "k1",
        "--base-url",
        "https://store.example.test/archives",
        "--listings",
        str(tmp_path / "listings"),
        "--out",
        str(tmp_path / "index"),
        str(tmp_path / "dist" / "opendj.test-mod-1.0.0.zip"),
    ]
    if name == "dark.png":
        assert plugin_store.main(argv) == 0  # control: PNG bytes named .png publish
        return
    with pytest.raises(SystemExit, match="not image/webp"):
        plugin_store.main(argv)
    assert not (tmp_path / "index" / "media").exists()


@pytest.mark.parametrize("size", ["fits", "too-large"])
def test_an_index_larger_than_clients_read_is_never_signed(tmp_path: Path, size: str) -> None:
    """A catalog past the 4 MiB transport cap was signed, then refused by every client as too-large (Codex on PR #6522)."""
    from apps.plugins.catalog import MAX_INDEX_BYTES

    key = tmp_path / "store-key.pem"
    _new_key(key)
    src = module_plugin().write_dir(tmp_path / "src")
    assert plugin_store.main(["pack", str(src), "--out", str(tmp_path / "dist")]) == 0
    listing_dir = tmp_path / "listings" / "opendj.test-mod"
    listing_dir.mkdir(parents=True)
    (listing_dir / "dark.png").write_bytes(png_bytes(width=7, height=5))
    listing, _ = listing_for("opendj.test-mod")
    listing["screenshots"] = [{"file": "dark.png", "alt": "The module", "theme": "dark"}]
    (listing_dir / "listing.json").write_text(json.dumps(listing))
    reason = "x" * (MAX_INDEX_BYTES - 16_384 if size == "fits" else MAX_INDEX_BYTES)
    blocklist = tmp_path / "blocklist.json"
    blocklist.write_text(json.dumps([{"id": "opendj.other-mod", "versions": ["0.1.0"], "reason": reason}]))
    argv = [
        "index",
        "--channel",
        "stable",
        "--key",
        str(key),
        "--key-id",
        "k1",
        "--base-url",
        "https://store.example.test/archives",
        "--listings",
        str(tmp_path / "listings"),
        "--blocklist",
        str(blocklist),
        "--out",
        str(tmp_path / "index"),
        str(tmp_path / "dist" / "opendj.test-mod-1.0.0.zip"),
    ]
    if size == "fits":
        assert plugin_store.main(argv) == 0  # control: just under the cap still signs
        assert len((tmp_path / "index" / "stable.json").read_bytes()) <= MAX_INDEX_BYTES
        return
    with pytest.raises(SystemExit, match="clients read at most"):
        plugin_store.main(argv)
    assert not (tmp_path / "index" / "stable.json").exists()


def test_hash_writes_the_one_canonical_manifest_serialization(tmp_path: Path) -> None:
    """The manifest is written as bytes, so no platform newline translation can change the archive hash.

    Codex on PR #6522: Path.write_text would write CRLF on Windows. The tool now
    writes ``serialize_manifest`` bytes; nothing here replaces library code.
    """
    src = module_plugin().write_dir(tmp_path / "src")
    assert plugin_store.main(["hash", str(src)]) == 0
    written = (src / "opendj-plugin.json").read_bytes()
    assert written == plugin_store.serialize_manifest(json.loads(written))
    assert b"\r" not in written and written.endswith(b"}\n")
    assert plugin_store.main(["hash", str(src)]) == 0
    assert (src / "opendj-plugin.json").read_bytes() == written  # stable on a second run


def test_index_refuses_an_archive_every_client_would_refuse(tmp_path: Path) -> None:
    """The index signed a ZIP changed after pack; no client could ever install it (Codex on PR #6522)."""
    import zipfile

    key = tmp_path / "store-key.pem"
    _new_key(key)
    src = module_plugin().write_dir(tmp_path / "src")
    assert plugin_store.main(["pack", str(src), "--out", str(tmp_path / "dist")]) == 0
    archive = tmp_path / "dist" / "opendj.test-mod-1.0.0.zip"
    listing_dir = tmp_path / "listings" / "opendj.test-mod"
    listing_dir.mkdir(parents=True)
    (listing_dir / "dark.png").write_bytes(png_bytes())
    listing, _ = listing_for("opendj.test-mod")
    listing["screenshots"] = [{"file": "dark.png", "alt": "The module", "theme": "dark"}]
    (listing_dir / "listing.json").write_text(json.dumps(listing))

    def index(out: str) -> list[str]:
        return [
            "index",
            "--channel",
            "stable",
            "--key",
            str(key),
            "--key-id",
            "k1",
            "--base-url",
            "https://store.example.test/archives",
            "--listings",
            str(tmp_path / "listings"),
            "--out",
            str(tmp_path / out),
            str(archive),
        ]

    assert plugin_store.main(index("good")) == 0  # control: the archive as packed
    with zipfile.ZipFile(archive, "a") as zf:
        zf.writestr("python/apps/plugtest_mod/extra.py", "print('not in the manifest')\n")
    with pytest.raises(SystemExit, match="every client would refuse it"):
        plugin_store.main(index("bad"))
    assert not (tmp_path / "bad").exists()  # checked before any media or index was written


def _real_webp() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (6, 4), (40, 40, 40)).save(out, "WEBP")
    return out.getvalue()


def _image_less_webp() -> bytes:
    """Well formed RIFF with only a VP8X header chunk: no bitstream a browser could show."""
    vp8x = b"VP8X" + (10).to_bytes(4, "little") + b"\x00" * 4 + (5).to_bytes(3, "little") + (3).to_bytes(3, "little")
    return b"RIFF" + (4 + len(vp8x)).to_bytes(4, "little") + b"WEBP" + vp8x


def _huge_png() -> bytes:
    """One pixel over the limit, solid, so it compresses to a few kilobytes."""
    from PIL import Image

    out = io.BytesIO()
    Image.new("L", (4097, 4096), 40).save(out, "PNG", optimize=True)
    return out.getvalue()


@pytest.mark.parametrize("image", ["real", "image-less", "huge"])
def test_a_screenshot_that_does_not_decode_is_never_published(tmp_path: Path, image: str) -> None:
    """A well-formed WebP with no image passed the header checks and was signed; a small PNG over the
    pixel limit was decoded whole before any check (Codex on PR #6522)."""
    key = tmp_path / "store-key.pem"
    _new_key(key)
    src = module_plugin().write_dir(tmp_path / "src")
    assert plugin_store.main(["pack", str(src), "--out", str(tmp_path / "dist")]) == 0
    listing_dir = tmp_path / "listings" / "opendj.test-mod"
    listing_dir.mkdir(parents=True)
    name = "dark.png" if image == "huge" else "dark.webp"
    data = {"real": _real_webp, "image-less": _image_less_webp, "huge": _huge_png}[image]()
    assert len(data) < 1024 * 1024  # under the byte limit: only the pixel limit stops it
    (listing_dir / name).write_bytes(data)
    listing, _ = listing_for("opendj.test-mod")
    listing["screenshots"] = [{"file": name, "alt": "The module", "theme": "dark"}]
    (listing_dir / "listing.json").write_text(json.dumps(listing))
    argv = [
        "index",
        "--channel",
        "stable",
        "--key",
        str(key),
        "--key-id",
        "k1",
        "--base-url",
        "https://store.example.test/archives",
        "--listings",
        str(tmp_path / "listings"),
        "--out",
        str(tmp_path / "index"),
        str(tmp_path / "dist" / "opendj.test-mod-1.0.0.zip"),
    ]
    if image == "real":
        assert plugin_store.main(argv) == 0  # control: a real WebP publishes
        return
    with pytest.raises(SystemExit, match="pixel limit" if image == "huge" else "does not decode"):
        plugin_store.main(argv)
    assert not (tmp_path / "index" / "stable.json").exists()


@pytest.mark.parametrize("linked", ["none", "plugin-folder", "manifest", "listing-folder", "listing-json"])
def test_a_linked_plugin_or_listing_folder_is_never_hashed_packed_or_indexed(tmp_path: Path, linked: str) -> None:
    """The symlink walk started below the folder it was given, so a linked folder read and rewrote its target
    (Codex on PR #6522)."""
    key = tmp_path / "store-key.pem"
    _new_key(key)
    real = module_plugin().write_dir(tmp_path / "real")
    src = real
    if linked == "plugin-folder":
        src = tmp_path / "src"
        symlink_or_skip(src, real, target_is_directory=True)
    elif linked == "manifest":
        shutil.move(str(real / "opendj-plugin.json"), tmp_path / "manifest.json")
        symlink_or_skip((real / "opendj-plugin.json"), tmp_path / "manifest.json")
    listings = tmp_path / "listings"
    listing, media = listing_for("opendj.test-mod")
    real_listing = tmp_path / ("real-listing" if linked == "listing-folder" else "listings/opendj.test-mod")
    real_listing.mkdir(parents=True)
    listing["screenshots"] = [{"file": "dark.png", "alt": "The module", "theme": "dark"}]
    (real_listing / "dark.png").write_bytes(next(iter(media.values())))
    if linked == "listing-json":
        (tmp_path / "listing.json").write_text(json.dumps(listing))
        symlink_or_skip((real_listing / "listing.json"), tmp_path / "listing.json")
    else:
        (real_listing / "listing.json").write_text(json.dumps(listing))
    if linked == "listing-folder":
        listings.mkdir()
        symlink_or_skip((listings / "opendj.test-mod"), real_listing, target_is_directory=True)
    index = [
        "index",
        "--channel",
        "stable",
        "--key",
        str(key),
        "--key-id",
        "k1",
        "--base-url",
        "https://store.example.test/archives",
        "--listings",
        str(listings),
        "--out",
        str(tmp_path / "index"),
        str(tmp_path / "dist" / "opendj.test-mod-1.0.0.zip"),
    ]
    pack = ["pack", str(src), "--out", str(tmp_path / "dist")]
    if linked in ("none", "listing-folder", "listing-json"):
        assert plugin_store.main(["hash", str(src)]) == 0
        assert plugin_store.main(pack) == 0
        if linked == "none":  # control
            assert plugin_store.main(index) == 0
            return
        with pytest.raises(SystemExit, match="symlink"):
            plugin_store.main(index)
        assert not (tmp_path / "index" / "stable.json").exists()
        return
    before = (tmp_path / "manifest.json" if linked == "manifest" else real / "opendj-plugin.json").read_bytes()
    for argv in (["hash", str(src)], pack):
        with pytest.raises(SystemExit, match="symlink"):
            plugin_store.main(argv)
    assert (tmp_path / "manifest.json" if linked == "manifest" else real / "opendj-plugin.json").read_bytes() == before
    assert not (tmp_path / "dist").exists()


_INDEX_CAPPED = """
import json, resource, sys
from scripts import plugin_store
limit = int(sys.argv[1])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole archive now fails
try:
    print(plugin_store.main(json.loads(sys.argv[2])))
except SystemExit as exc:
    print(exc.code)
"""


@pytest.mark.skipif(os.name == "nt", reason="RLIMIT_AS is POSIX; Windows has no per-process address cap")
@pytest.mark.parametrize("archive", ["real", "huge", "huge-screenshot"])
def test_an_oversized_archive_is_refused_without_reading_it_whole(tmp_path: Path, archive: str) -> None:
    """index read every archive, and every screenshot, whole before checking its size (Codex on PR #6522)."""
    import subprocess
    import sys

    key = tmp_path / "store-key.pem"
    _new_key(key)
    src = module_plugin().write_dir(tmp_path / "src")
    assert plugin_store.main(["pack", str(src), "--out", str(tmp_path / "dist")]) == 0
    built = tmp_path / "dist" / "opendj.test-mod-1.0.0.zip"
    listing_dir = tmp_path / "listings" / "opendj.test-mod"
    listing_dir.mkdir(parents=True)
    (listing_dir / "dark.png").write_bytes(png_bytes(width=7, height=5))
    listing, _ = listing_for("opendj.test-mod")
    listing["screenshots"] = [{"file": "dark.png", "alt": "The module", "theme": "dark"}]
    (listing_dir / "listing.json").write_text(json.dumps(listing))
    limit = 1 << 30
    if archive != "real":
        with (built if archive == "huge" else listing_dir / "dark.png").open("r+b") as handle:
            handle.truncate(4 * limit)  # far past the address-space limit, without using the disk
    argv = [
        "index",
        "--channel",
        "stable",
        "--key",
        str(key),
        "--key-id",
        "k1",
        "--base-url",
        "https://store.example.test/archives",
        "--listings",
        str(tmp_path / "listings"),
        "--out",
        str(tmp_path / "index"),
        str(built),
    ]
    result = subprocess.run(
        [sys.executable, "-c", _INDEX_CAPPED, str(limit), json.dumps(argv)],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    if archive == "real":  # control: a real archive still signs under the same limit
        assert result.stdout.splitlines()[-1] == "0" and (tmp_path / "index" / "stable.json").is_file()
        return
    assert (
        "every client would refuse it (too-large)"
        if archive == "huge"
        else "'dark.png' is over 1048576 bytes, so every client would refuse it"
    ) in result.stdout
    assert not (tmp_path / "index").exists()


@pytest.mark.parametrize("manifest", ["valid", "invalid"])
def test_a_refused_hash_leaves_the_source_manifest_untouched(tmp_path: Path, manifest: str) -> None:
    """hash overwrote opendj-plugin.json before validating it, so a refusal still rewrote it (Codex on PR #6522)."""
    from apps.plugins.manifest import ManifestError

    src = module_plugin().write_dir(tmp_path / "src")
    raw = json.loads((src / "opendj-plugin.json").read_text(encoding="utf-8"))
    raw["files"] = {}
    if manifest == "invalid":
        raw["version"] = "not a version"
    before = json.dumps(raw).encode("utf-8")
    (src / "opendj-plugin.json").write_bytes(before)
    if manifest == "valid":  # control: a valid manifest is still rewritten with its hashes
        assert plugin_store.main(["hash", str(src)]) == 0
        assert json.loads((src / "opendj-plugin.json").read_bytes())["files"]
        return
    with pytest.raises(ManifestError):
        plugin_store.main(["hash", str(src)])
    assert (src / "opendj-plugin.json").read_bytes() == before
