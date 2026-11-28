"""Pure feed and manifest helpers for :mod:`scripts.electron_release`, split out of it.

:mod:`scripts.electron_release` stays the entry point (``python -m scripts.electron_release``) and
re-exports every name here, so callers and tests import from it unchanged.
"""

from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime
from pathlib import Path

import yaml

from scripts.release_identity import release_asset_url

PUBLIC_REPO = "maintainer/issue-assets"
PLATFORM_KEY = "darwin-aarch64"
#: The feed directory the shell installs from; a test pins it to UPDATE_FEED_URL in src/updater.ts.
UPDATE_FEED_URL = "https://github.com/maintainer/issue-assets/releases/latest/download"
#: electron-updater's download cache folder name, electron-builder's `${name}-updater`.
UPDATER_CACHE_DIR = "opendj-desktop-electron-updater"


class ReleaseError(RuntimeError):
    """A release step failed or its proof did not hold. The message names what and why."""


def app_update_config() -> str:
    """``Contents/Resources/app-update.yml``: electron-updater's downloadUpdate() opens it even after setFeedURL()."""
    return yaml.safe_dump(
        {"provider": "generic", "url": UPDATE_FEED_URL, "updaterCacheDirName": UPDATER_CACHE_DIR}, sort_keys=False
    )


def write_app_update_config(app: Path) -> None:
    """electron-builder writes it only for updatable targets, never for ``--dir``; measured on the Air,
    Tue 3 Nov 2026: a ``--dir`` pack had none and downloadUpdate() failed ENOENT. Written before signing."""
    (app / "Contents" / "Resources" / "app-update.yml").write_text(app_update_config(), encoding="utf-8")


# ----- feeds -------------------------------------------------------------------


def sha512_b64(path: Path) -> str:
    digest = hashlib.sha512()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return base64.b64encode(digest.digest()).decode("ascii")


def release_notes(notes: str, git_sha: str) -> str:
    """Feed notes: the user-facing line, then ``built from <sha>``, which the engine's
    same-version check and release.sh's retry validation read."""
    build_line = f"built from {git_sha}"
    return f"{notes.strip()}\n\n{build_line}" if notes.strip() else build_line


def latest_mac_yml(version: str, zip_path: Path, git_sha: str, release_date: datetime, notes: str = "") -> str:
    """electron-updater generic feed. The url is relative: it resolves against the feed directory."""
    digest = sha512_b64(zip_path)
    feed = {
        "version": version,
        "files": [{"url": zip_path.name, "sha512": digest, "size": zip_path.stat().st_size}],
        "path": zip_path.name,
        "sha512": digest,
        "releaseDate": release_date.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "releaseNotes": release_notes(notes, git_sha),
    }
    return yaml.safe_dump(feed, sort_keys=False)


def check_feed_matches(feed_text: str, zip_path: Path, version: str) -> None:
    """Raise unless the feed names exactly these zip bytes at this version."""
    feed = yaml.safe_load(feed_text)
    files = feed.get("files") or []
    if feed.get("version") != version:
        raise ReleaseError(f"latest-mac.yml version is {feed.get('version')!r}, expected {version}")
    if len(files) != 1 or files[0].get("url") != zip_path.name or feed.get("path") != zip_path.name:
        raise ReleaseError(f"latest-mac.yml does not name {zip_path.name} as its only file: {files}")
    actual = sha512_b64(zip_path)
    if files[0].get("sha512") != actual or feed.get("sha512") != actual:
        raise ReleaseError(f"latest-mac.yml sha512 does not match {zip_path.name}")
    if files[0].get("size") != zip_path.stat().st_size:
        raise ReleaseError(f"latest-mac.yml size {files[0].get('size')} is not {zip_path.stat().st_size}")


def bridge_manifest(
    version: str, git_sha: str, archive_name: str, signature: str, channel: str, pub_date: datetime, notes: str = ""
) -> dict:
    """The Tauri ``latest.json`` whose archive is the Electron app (spec section c)."""
    if not signature.strip():
        raise ReleaseError("the bridge archive's minisign signature is empty")
    return {
        "version": version,
        "notes": release_notes(notes, git_sha),
        "pub_date": pub_date.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "channel": channel,
        "platforms": {
            PLATFORM_KEY: {"signature": signature.strip(), "url": release_asset_url(PUBLIC_REPO, version, archive_name)}
        },
    }
