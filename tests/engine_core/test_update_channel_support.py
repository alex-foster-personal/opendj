"""Shared fixtures and helpers for update channel tests."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import yaml

from apps.engine_core.build_info import BuildIdentity, BuildInfoOut
from apps.engine_core.update_channel import UPDATE_FEED_URL, parse_version

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
TAURI_CONF: Path = REPO_ROOT / "apps/desktop/src-tauri/tauri.conf.json"

RUNNING_VERSION: str = json.loads(TAURI_CONF.read_text(encoding="utf-8"))["version"]
RUNNING_SHA_FULL: str = "0d41a28c0000000000000000000000000000beef"
KEY: str = "darwin-aarch64"
OLD_ENGINE_PORT: int = 8685
NEW_ENGINE_PORT: int = 9999


def _bump_patch_version(version: str) -> str:
    parsed = parse_version(version, "test fixture")
    return f"{parsed.major}.{parsed.minor}.{parsed.patch + 1}"


def _identity(app_version: str | None = RUNNING_VERSION) -> BuildIdentity:
    return BuildIdentity(
        info=BuildInfoOut(
            source="payload",
            engine_version="0.1.0",
            git_sha="0d41a28c",
            git_sha_full=RUNNING_SHA_FULL,
            git_branch="main",
            git_dirty=False,
            built_at_utc="2026-08-31T12:00:00Z",
            built_at_kind="payload-build",
            app_version=app_version,
        ),
        failure=None,
    )


def _repo_identity(app_version: str | None = RUNNING_VERSION) -> BuildIdentity:
    return BuildIdentity(
        info=BuildInfoOut(
            source="repo",
            engine_version="0.1.0",
            git_sha="0d41a28c",
            git_sha_full=RUNNING_SHA_FULL,
            git_branch="main",
            git_dirty=False,
            built_at_utc="2026-08-31T12:00:00Z",
            built_at_kind="engine-start",
            app_version=app_version,
        ),
        failure=None,
    )


def _manifest(version: str, *, notes: str = "", key: str = KEY) -> dict[str, object]:
    return {
        "version": version,
        "notes": notes,
        "pub_date": "2026-09-01T00:00:00Z",
        "platforms": {
            key: {
                "signature": "dW50cnVzdGVkIGNvbW1lbnQ6IHNpZw==",
                "url": f"https://example.invalid/OpenDJ-{version}.app.tar.gz",
            }
        },
    }


ELECTRON_ENDPOINT: str = f"{UPDATE_FEED_URL}/latest-mac.yml"
#: The Tauri bridge feed one release also writes; the Tauri-format cases name it explicitly.
TAURI_ENDPOINT: str = f"{UPDATE_FEED_URL}/latest.json"


def _electron_feed(version: str, *, notes: str = "", zip_suffix: str = "-arm64-mac.zip") -> dict[str, object]:
    """An electron-updater ``latest-mac.yml``, as scripts/electron_release.py writes it."""
    zip_name = f"OpenDJ-{version}{zip_suffix}"
    return {
        "version": version,
        "files": [{"url": zip_name, "sha512": "c2hhNTEy", "size": 123}],
        "path": zip_name,
        "sha512": "c2hhNTEy",
        "releaseDate": "2026-09-01T00:00:00.000Z",
        "releaseNotes": notes,
    }


def _feed_ok(body: object):
    return lambda request: httpx.Response(200, text=yaml.safe_dump(body))


def _client(handler) -> httpx.Client:
    """An httpx client whose transport is a function, so no socket is opened."""
    return httpx.Client(transport=httpx.MockTransport(handler))


def _json_ok(body: object):
    return lambda request: httpx.Response(200, json=body)
