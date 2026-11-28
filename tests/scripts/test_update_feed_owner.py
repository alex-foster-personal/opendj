"""Pin public update-feed owner strings (GitHub issue #5804).

Private source must keep `maintainer/issue-assets` on every updater
path. A mirror recipe once rewrote the org to `github.com/maintainer`, a real
GitHub account unrelated to this project.
"""

from __future__ import annotations

import json
from pathlib import Path

from apps.engine_core.update_channel import UPDATE_FEED_URL

REPO_ROOT = Path(__file__).resolve().parents[2]

PUBLIC_HOST = "maintainer/issue-assets"
FOREIGN_OWNER = "github.com/maintainer"

FILES = (
    "docs/auto-update.md",
    "scripts/release.sh",
    "apps/desktop/electron/src/updater.ts",
    "scripts/release_semver.py",
    "justfile",
    "apps/engine_core/update_channel.py",
    "apps/desktop/src-tauri/tauri.conf.json",
)

TAURI_LATEST_JSON = (
    "https://github.com/maintainer/issue-assets/"
    "releases/latest/download/latest.json"
)


def test_updater_publication_files_name_the_project_release_host() -> None:
    for rel in FILES:
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert PUBLIC_HOST in text, f"missing {PUBLIC_HOST!r} in {rel}"


def test_updater_publication_files_do_not_name_the_foreign_github_owner() -> None:
    for rel in FILES:
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert FOREIGN_OWNER not in text, f"foreign owner {FOREIGN_OWNER!r} in {rel}"


def test_tauri_updater_endpoint_is_the_public_latest_json() -> None:
    conf_path = REPO_ROOT / "apps/desktop/src-tauri/tauri.conf.json"
    conf = json.loads(conf_path.read_text(encoding="utf-8"))
    endpoints = conf["plugins"]["updater"]["endpoints"]
    assert endpoints == [TAURI_LATEST_JSON], (
        f"expected single Tauri endpoint {TAURI_LATEST_JSON!r}, got {endpoints!r}"
    )
    pubkey = conf["plugins"]["updater"]["pubkey"]
    assert isinstance(pubkey, str) and len(pubkey) > 40, (
        "without a pubkey the updater cannot verify a package and check() fails"
    )


def test_engine_and_electron_share_the_public_feed_directory() -> None:
    expected = "https://github.com/maintainer/issue-assets/releases/latest/download"
    assert expected == UPDATE_FEED_URL
    updater_ts = (REPO_ROOT / "apps/desktop/electron/src/updater.ts").read_text(encoding="utf-8")
    assert expected in updater_ts
