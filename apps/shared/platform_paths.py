"""Single home for every OS-branching path decision in the codebase.

``apps/shared/paths.py`` re-exports the platform-dependent constants defined
here so existing ``from apps.shared.paths import ...`` call sites keep
working unchanged. New code that needs OS-aware resolution (the Windows
portability path map, the share-root rule) should import from this module
directly.

Fail-fast contract: nothing here silently guesses a path. An unresolvable
foreign-absolute path (e.g. a Mac ``/Users/...`` FolderPath read on Windows
with no matching :class:`PathMap` entry) comes back as an explicit
``MappedPath(resolved=None, mapped=False, reason="unmapped:<platform>")`` --
never a fabricated ``Path`` that happens to not exist.

Implementation is split across :mod:`apps.shared.platform_paths_streaming`,
:mod:`apps.shared.platform_paths_resolve`, and :mod:`apps.shared.platform_paths_assets`;
this module keeps the path roots and re-exports the public surface.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from apps.shared import fd_anchored_walk, fs_residency
from apps.shared.library_mode import crate_root

# ----- Platform identity --------------------------------------------------
PLATFORM: str = sys.platform
IS_DARWIN: bool = PLATFORM == "darwin"
IS_WINDOWS: bool = PLATFORM == "win32"

HOME: Path = Path.home()

# ----- Project root / data dir (platform-independent, but needed here for
# ----- load_path_map's default source) ------------------------------------
# This file lives at ``<project>/apps/shared/platform_paths.py`` ->
# parents[2] is the project root.
PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]
DATA_DIR_ENV: str = "MDT_DATA_DIR"
DATA_DIR: Path = Path(os.environ.get(DATA_DIR_ENV, PROJECT_ROOT / "data"))


def default_ingest_inbox() -> Path:
    """Return the ingest staging inbox for this process.

    When ``MDT_DATA_DIR`` is set (worktrees, adversarial sandboxes,
    ``--data-dir`` engines), staging lives under that data dir so uploads
    never escape the instance sandbox. When unset (normal desktop daemon),
    staging stays under ``~/Music/Manual Library/_ingest``.
    """
    if DATA_DIR_ENV in os.environ:
        return DATA_DIR / "Manual Library" / "_ingest"
    return HOME / "Music" / "Manual Library" / "_ingest"


INGEST_INBOX: Path = default_ingest_inbox()


def rekordbox_app_dir() -> Path:
    """Return the platform-specific rekordbox application directory.

    darwin: ``~/Library/Pioneer/rekordbox``.
    win32: ``%APPDATA%/Pioneer/rekordbox``; raises ``RuntimeError`` if
    ``APPDATA`` is unset (fail fast -- never guess a Windows profile path).
    else (linux/CI): ``~/.Pioneer/rekordbox`` -- a documented placeholder
    used only for path composition, never required to exist.
    """
    if IS_DARWIN:
        return HOME / "Library" / "Pioneer" / "rekordbox"
    if IS_WINDOWS:
        appdata = os.environ.get("APPDATA")
        if not appdata:
            raise RuntimeError(
                "APPDATA environment variable is not set; cannot locate the "
                "Windows rekordbox app dir (%APPDATA%/Pioneer/rekordbox)."
            )
        return Path(appdata) / "Pioneer" / "rekordbox"
    return HOME / ".Pioneer" / "rekordbox"


REKORDBOX_APP_DIR: Path = rekordbox_app_dir()
REKORDBOX_LIVE_DB: Path = REKORDBOX_APP_DIR / "master.db"


def compute_share_root() -> Path:
    """Pioneer share root for this process.

    Remote mode serves ANLZ from ``$MDT_CRATE_ROOT/pioneer-share`` so
    ``/PIONEER/...`` AnalysisDataPath rows land in the crate, not
    ``~/.Pioneer/rekordbox/share``. Local mode keeps the platform app dir.
    Explicit ``MDT_LIBRARY_MODE=remote`` only -- never inferred from hostname.
    """
    raw_mode = os.environ.get("MDT_LIBRARY_MODE", "").strip().lower()
    if raw_mode == "remote":
        return crate_root() / "pioneer-share"
    return rekordbox_app_dir() / "share"


def refresh_share_root() -> Path:
    """Recompute :data:`SHARE_ROOT` after library-mode env is applied."""
    global SHARE_ROOT
    SHARE_ROOT = compute_share_root()
    fd_anchored_walk.reset_root_anchors()
    return SHARE_ROOT


def reanchor_share_root() -> bool:
    """Trust the share root as the directory it is now (``fd_anchored_walk.reanchor_root``)."""
    return fd_anchored_walk.reanchor_root(SHARE_ROOT)


SHARE_ROOT: Path = compute_share_root()

# ----- djay Pro -------------------------------------------------------------
# djay Pro is macOS-only; off-darwin this Path is still composed (consumers
# already guard with .exists()) but documented as unavailable.
DJAY_LIVE_DB: Path = (
    HOME / "Music" / "djay" / "djay Media Library.djayMediaLibrary" / "MediaLibrary.db"
)


# ----- Filesystem music library --------------------------------------------
def _parse_music_roots(configured_roots: str) -> list[Path]:
    """Parse a configured, path-separator-delimited music-root list."""
    roots = [
        Path(entry.strip()).expanduser()
        for entry in configured_roots.split(os.pathsep)
        if entry.strip()
    ]
    if not roots:
        raise ValueError("MDT_MUSIC_ROOTS is configured but contains no usable paths.")
    return roots


MUSIC_ROOTS: list[Path] = (
    _parse_music_roots(os.environ["MDT_MUSIC_ROOTS"])
    if "MDT_MUSIC_ROOTS" in os.environ
    else [HOME / "Music"]
)

from apps.shared.platform_paths_assets import (  # noqa: E402
    AssetResolver,
    _contained_asset_path,
    resolve_asset_path,
    resolve_asset_sibling,
)
from apps.shared.platform_paths_resolve import (  # noqa: E402
    MappedPath,
    PathMap,
    _is_foreign_absolute,
    _rewrite_with_path_map,
    is_any_absolute,
    load_path_map,
    may_remap,
    normalise_path_prefix,
    resolve_library_path,
    resolve_local,
)
from apps.shared.platform_paths_streaming import (  # noqa: E402
    STREAMING_PREFIXES,
    StreamingProvider,
    is_streaming_row,
    is_streaming_uri,
    is_unplayable_path,
    streaming_provider,
)

__all__ = [
    "AssetResolver",
    "DATA_DIR",
    "DATA_DIR_ENV",
    "DJAY_LIVE_DB",
    "HOME",
    "INGEST_INBOX",
    "IS_DARWIN",
    "IS_WINDOWS",
    "MappedPath",
    "MUSIC_ROOTS",
    "PathMap",
    "PLATFORM",
    "PROJECT_ROOT",
    "REKORDBOX_APP_DIR",
    "REKORDBOX_LIVE_DB",
    "SHARE_ROOT",
    "STREAMING_PREFIXES",
    "StreamingProvider",
    "_parse_music_roots",
    "compute_share_root",
    "default_ingest_inbox",
    "is_any_absolute",
    "is_streaming_row",
    "is_streaming_uri",
    "is_unplayable_path",
    "load_path_map",
    "may_remap",
    "normalise_path_prefix",
    "reanchor_share_root",
    "refresh_share_root",
    "rekordbox_app_dir",
    "resolve_asset_path",
    "resolve_asset_sibling",
    "resolve_library_path",
    "resolve_local",
    "streaming_provider",
]