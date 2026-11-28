"""Library path-map load and FolderPath resolution for :mod:`apps.shared.platform_paths`."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from apps.shared import fs_residency
from apps.shared.library_mode import is_mac_users_path
from apps.shared.platform_paths_streaming import is_unplayable_path

import apps.shared.platform_paths as _pp


# ----- Path map (explicit Mac -> Windows library relocation) ---------------
@dataclass(frozen=True)
class PathMap:
    """Ordered set of ``(from_prefix, to_prefix)`` rewrite rules.

    ``entries`` is sorted longest-``from`` first by :func:`load_path_map` so
    nested prefixes resolve to their most specific match.
    """

    entries: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class MappedPath:
    """Result of :func:`resolve_library_path`.

    ``resolved is None`` IS the explicit "could not resolve this path on
    this machine" state -- callers must handle it, never assume a Path.
    """

    original: str
    resolved: Path | None
    mapped: bool
    reason: str


_EMPTY_PATH_MAP: PathMap = PathMap(entries=())


def normalise_path_prefix(path: str) -> str:
    """Trim a non-root map separator without turning a drive root relative."""
    if path == "/" or (len(path) == 3 and path[1] == ":" and path[2] in "/\\"):
        return path
    return path.rstrip("/\\")


def load_path_map(data_dir: Path | None = None) -> PathMap:
    """Load the active :class:`PathMap`.

    Source order: env ``MDT_PATH_MAP`` (path to a JSON file) -> else
    ``data_dir / "path-map.json"`` when supplied -> else
    ``DATA_DIR / "path-map.json"`` -> else an empty map.

    JSON shape: ``{"entries": [{"from": "...", "to": "..."}]}``. Entries are
    sorted longest-``from`` first so nested prefixes win. Raises on
    malformed JSON or a non-list ``entries`` -- fail fast, never swallow a
    broken config.
    """
    env_path = os.environ.get("MDT_PATH_MAP")
    if env_path:
        map_path = Path(env_path)
    else:
        map_path = (data_dir or _pp.DATA_DIR) / "path-map.json"

    if not map_path.is_file():
        return _EMPTY_PATH_MAP

    try:
        raw = json.loads(map_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"malformed JSON in path map {map_path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise ValueError(f"path map {map_path} must be a JSON object, got {type(raw).__name__}")

    entries_raw = raw.get("entries", [])
    if not isinstance(entries_raw, list):
        raise ValueError(f"path map {map_path} 'entries' must be a list, got {type(entries_raw).__name__}")

    entries: list[tuple[str, str]] = []
    for item in entries_raw:
        if not isinstance(item, dict) or "from" not in item or "to" not in item:
            raise ValueError(f"path map {map_path} entry must be an object with 'from' and 'to' keys, got {item!r}")
        from_prefix = item["from"]
        to_prefix = item["to"]
        if not isinstance(from_prefix, str) or not isinstance(to_prefix, str):
            raise ValueError(f"path map {map_path} entries must contain string paths")
        if not from_prefix or not to_prefix:
            raise ValueError(f"path map {map_path} entries must not contain empty paths")
        if not is_any_absolute(from_prefix) or not is_any_absolute(to_prefix):
            raise ValueError(f"path map {map_path} entries must use absolute paths")
        if _has_parent_reference(from_prefix) or _has_parent_reference(to_prefix):
            raise ValueError(f"path map {map_path} entries must not contain '..' segments")
        normalised_from = normalise_path_prefix(from_prefix)
        normalised_to = normalise_path_prefix(to_prefix)
        if not is_any_absolute(normalised_from) or not is_any_absolute(normalised_to):
            raise ValueError(f"path map {map_path} entries must use absolute paths")
        entries.append((normalised_from, normalised_to))

    entries.sort(key=lambda pair: len(pair[0]), reverse=True)
    return PathMap(entries=tuple(entries))


def _is_windows_absolute(path: str) -> bool:
    parsed = PureWindowsPath(path)
    if not parsed.is_absolute():
        return False
    if parsed.drive.startswith("\\\\"):
        return True
    return len(parsed.drive) == 2 and parsed.drive[1] == ":" and parsed.drive[0].isalpha()


def _is_foreign_absolute(path: str) -> bool:
    """True if ``path`` is an absolute path native to a DIFFERENT OS.

    On win32: a POSIX-rooted path (leading ``/``, not a drive letter or
    UNC share) is foreign.
    On non-win32: a Windows drive-letter path (``C:\\...`` / ``C:/...``) or
    a UNC path (``\\\\server\\share``) is foreign.

    Explicit and small on purpose -- no ``os.path`` heuristics that guess.
    """
    if _pp.IS_WINDOWS:
        return PurePosixPath(path).is_absolute() and not _is_windows_absolute(path)
    return _is_windows_absolute(path)


def is_any_absolute(path: str) -> bool:
    """Return whether ``path`` is absolute in either supported syntax."""
    return PurePosixPath(path).is_absolute() or _is_windows_absolute(path)


def _has_parent_reference(path: str) -> bool:
    """Reject lexical traversal before it reaches a filesystem operation.

    Both separators are folded first: on Windows the traversal arrives as
    ``D:\\lib\\..\\etc``, and a POSIX-only split would wave it through.
    """
    return ".." in path.replace("\\", "/").split("/")


def resolve_local(path: Path) -> Path:
    """``Path.resolve`` for paths THIS OS can actually address.

    A foreign-absolute path has no location on this machine, and
    ``Path.resolve`` does not say so -- on Windows it silently anchors a
    drive-less ``/Users/user`` to the current drive (``D:/Users/user``), which
    is a fabricated path that then compares unequal to the one the caller
    passed in. Foreign-absolute paths come back untouched; native ones
    resolve as before so symlinked roots still normalise.

    The Windows arm asks the Path, not its text: ``WindowsPath`` renders a
    Mac ``/Users/user`` as ``\\Users\\user``, so the string test for a leading
    ``/`` never sees it. Rooted-but-drive-less IS the condition -- that is
    exactly the path whose location depends on the current drive.
    """
    if _pp.IS_WINDOWS:
        addressable = not (path.root and not path.drive)
    else:
        addressable = not _is_foreign_absolute(str(path))
    return path.resolve(strict=False) if addressable else path


def _rewrite_with_path_map(folder_path: str, path_map: PathMap) -> str | None:
    """Rewrite ``folder_path`` through the first matching prefix, or None."""
    for from_prefix, to_prefix in path_map.entries:
        suffix = _path_map_suffix(folder_path, from_prefix)
        if suffix is not None:
            return to_prefix + suffix
    return None


def may_remap(folder_path: str, path_map: PathMap) -> bool:
    """True when resolving ``folder_path`` could land on a different file. No I/O."""
    return folder_path.startswith("/PIONEER/") or _rewrite_with_path_map(folder_path, path_map) is not None


def _path_map_suffix(folder_path: str, from_prefix: str) -> str | None:
    """Return a boundary-safe mapped suffix, or ``None`` when no match.

    Plain ``startswith`` maps ``/Users/dj/Music-old`` through a
    ``/Users/dj/Music`` rule.  That is not a prefix containment relation.
    """
    if folder_path == from_prefix:
        return ""
    if not folder_path.startswith(from_prefix):
        return None
    suffix = folder_path[len(from_prefix) :]
    # One separator, not two: a Windows suffix opens with a single ``\``,
    # and ``\\`` only ever appears at the head of a UNC root.
    if not suffix.startswith(("/", "\\")) or _has_parent_reference(suffix):
        return None
    return suffix


def _is_native_absolute(path: str) -> bool:
    """True if ``path`` is absolute in the format THIS OS understands."""
    if _pp.IS_WINDOWS:
        return _is_windows_absolute(path)
    return PurePosixPath(path).is_absolute()


def resolve_library_path(folder_path: str, *, path_map: PathMap | None = None) -> MappedPath:
    """Resolve a state.db/rekordbox ``FolderPath`` to a filesystem path.

    The ONE resolver both the webui backend and the vocals CLI call. Order:

    1. Empty / streaming (tidal:/soundcloud:/spotify:) -> unmapped, explicit
       reason "streaming" (callers already special-case streaming upstream,
       but this stays defensive).
    2. ``/PIONEER/...`` share-relative -> ``SHARE_ROOT / path.lstrip("/")``,
       reason "share".
    3. Remote mode + Mac ``/Users/...`` prefix: skip native (a leftover
       ``/Users/user`` tree on Linux must not win). Path-map only, or
       ``resolved=None, reason="unmapped:remote"``.
    4. Absolute path native to THIS OS: if the file is materialised here,
       use it (reason "native"). If it is missing, apply :class:`PathMap`
       even when the stored path looks native -- a Mac ``/Users/...`` path
       is POSIX-native on Linux, so the old "foreign only" rule never
       remapped the crate onto agentbox.
    5. Foreign-absolute (e.g. a Mac path read on Windows) -> path-map or
       ``resolved=None, reason="unmapped:<platform>"``. Never fabricate a
       path that might not exist.
    """
    if path_map is None:
        path_map = _pp.load_path_map()

    if is_unplayable_path(folder_path):
        return MappedPath(original=folder_path, resolved=None, mapped=False, reason="streaming")

    if folder_path.startswith("/PIONEER/"):
        if _has_parent_reference(folder_path):
            return MappedPath(
                original=folder_path,
                resolved=None,
                mapped=False,
                reason="unsafe:share-path",
            )
        resolved = _pp.SHARE_ROOT / folder_path.lstrip("/")
        return MappedPath(original=folder_path, resolved=resolved, mapped=True, reason="share")

    rewritten = _rewrite_with_path_map(folder_path, path_map)
    remote_mode = os.environ.get("MDT_LIBRARY_MODE", "").strip().lower() == "remote"

    if remote_mode and is_mac_users_path(folder_path):
        if rewritten is not None:
            return MappedPath(
                original=folder_path,
                resolved=Path(rewritten),
                mapped=True,
                reason="path-map",
            )
        return MappedPath(original=folder_path, resolved=None, mapped=False, reason="unmapped:remote")

    if _is_native_absolute(folder_path):
        native_path = Path(folder_path)
        if fs_residency.is_materialised(native_path):
            return MappedPath(original=folder_path, resolved=native_path, mapped=True, reason="native")
        if rewritten is not None:
            return MappedPath(
                original=folder_path,
                resolved=Path(rewritten),
                mapped=True,
                reason="path-map",
            )
        return MappedPath(original=folder_path, resolved=native_path, mapped=True, reason="native")

    if _is_foreign_absolute(folder_path):
        if rewritten is not None:
            return MappedPath(
                original=folder_path,
                resolved=Path(rewritten),
                mapped=True,
                reason="path-map",
            )
        return MappedPath(original=folder_path, resolved=None, mapped=False, reason=f"unmapped:{_pp.PLATFORM}")

    # Neither native nor recognisably foreign (e.g. a bare relative path).
    return MappedPath(original=folder_path, resolved=None, mapped=False, reason=f"unmapped:{_pp.PLATFORM}")
