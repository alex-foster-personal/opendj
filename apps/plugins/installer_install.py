"""Install, verify, receipt and cleanup paths for plugin installs."""

from __future__ import annotations

import functools
import json
import os
import shutil
import stat
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import IO

from apps.plugins.catalog import MAX_INDEX_BYTES, CatalogEntry, CatalogError, parse_index
from apps.plugins.installer_staging import (
    _MAX_SIGNATURE_BYTES,
    DEV_ENV,
    MAX_ARCHIVE_BYTES,
    MAX_UNPACKED_BYTES,
    InstallError,
    Opener,
    _aside,
    _contained,
    _folder_or_unlink,
    _opened_archive,
    _receipt_backup,
    _receipt_folder,
    _remove_path,
    _restore_receipt,
    _streamed,
    _write_staged,
    dev_mode,
    file_sha256,
    install_dir,
    sha256_hex,
)
from apps.plugins.manifest import (
    MANIFEST_FILENAME,
    ManifestError,
    PluginManifest,
    is_plugin_id,
    parse_manifest,
    semver_key,
)
from apps.plugins.receipts import (
    RECEIPTS_DIRNAME,
    read_capped,
    receipt_paths,
)
from apps.plugins.receipts import (
    manifest_bytes as read_manifest_bytes,
)
from apps.plugins.regular import NotRegularFileError, open_regular_file
from apps.plugins.state import write_atomic
from apps.shared.semver import parse_semver


def install_archive(
    root: Path,
    archive: bytes,
    entry: CatalogEntry,
    *,
    then: Callable[[], None] | None = None,
    install_id: str | None = None,
) -> PluginManifest:
    """Install a store download. ``entry`` is the signed catalog row it came from.

    ``then`` runs once the new files are in place and before any old copy is
    deleted; if it raises, the old copy is put back. ``install_id`` is the id
    ``then`` writes into the install record, which lets crash recovery tell
    whether that record landed.
    """
    if len(archive) != entry.archive_size or sha256_hex(archive) != entry.archive_sha256:
        raise InstallError(
            "archive-mismatch",
            f"downloaded archive for {entry.manifest.plugin_id} does not match the signed catalog",
        )
    with _opened_archive(archive) as (manifest_bytes, manifest, payload):
        if manifest.to_wire() != entry.manifest.to_wire():
            raise InstallError("manifest-mismatch", "archive manifest differs from the signed catalog entry")
        _write_staged(root, manifest, manifest_bytes, payload, then, install_id)
    return manifest


def check_archive(archive: bytes, *, max_bytes: int = MAX_ARCHIVE_BYTES) -> PluginManifest:
    """Every check an install makes on an archive's own bytes, without installing it.

    The publishing tool runs this before signing, so it never signs an archive
    every client would refuse, including one past the size every client's
    download stops at (``max_bytes``, the install route's own cap).
    """
    if len(archive) > max_bytes:
        raise InstallError("too-large", f"archive is {len(archive)} bytes; clients download at most {max_bytes}")
    with _opened_archive(archive) as (_, manifest, payload):
        for rel, opener in payload.items():
            _streamed(manifest, rel, opener)
    return manifest


def _source_manifest(source: Path, environ: Mapping[str, str] | None) -> tuple[bytes, PluginManifest]:
    if not dev_mode(environ):
        raise InstallError("dev-mode-off", f"sideloading needs {DEV_ENV}=1 in the engine environment")
    manifest_path = source / MANIFEST_FILENAME
    for path in (source, manifest_path):
        if path.is_symlink():  # every file would be read from the link's target
            raise InstallError("unsafe-path", f"{path} is a symlink; sideload a real folder of regular files")
    if not manifest_path.is_file():
        raise InstallError("bad-archive", f"{source} has no {MANIFEST_FILENAME}")
    try:
        payload = read_manifest_bytes(manifest_path)
        return payload, parse_manifest(payload)
    except NotRegularFileError as exc:
        raise InstallError("bad-archive", f"{source}: {exc}") from exc
    except ManifestError as exc:
        raise InstallError("bad-manifest", str(exc)) from exc


def preview_directory(source: Path, *, environ: Mapping[str, str] | None = None) -> tuple[PluginManifest, str]:
    """What a sideload of ``source`` would ask consent for, and the sha256 of that exact manifest.

    Reads the manifest only; runs nothing. A sideload passes the digest back so
    consent covers only the build that was shown.
    """
    manifest_bytes, manifest = _source_manifest(source, environ)
    return manifest, sha256_hex(manifest_bytes)


def _source_file(source: Path, rel: str) -> IO[bytes]:
    """A sideload file's bytes, refused when it or any folder on the way to it is a symlink.

    Checking only the file misses a linked parent folder, which would copy
    bytes from outside the source into the install.
    """
    path = source
    for part in Path(rel).parts:
        path = path / part
        if path.is_symlink():
            raise InstallError("unsafe-path", f"{rel}: {part} is a symlink; plugins ship regular files only")
    if not path.is_file():
        raise InstallError("missing-file", f"{rel} is missing or not a regular file")
    try:
        return open_regular_file(path)
    except NotRegularFileError as exc:  # swapped since the check above
        raise InstallError("missing-file", f"{rel} is missing or not a regular file") from exc


def install_directory(
    root: Path,
    source: Path,
    *,
    environ: Mapping[str, str] | None = None,
    consent: Callable[[PluginManifest, str], None] | None = None,
    then: Callable[[], None] | None = None,
    install_id: str | None = None,
) -> PluginManifest:
    """Developer sideload. Refused unless ``MDT_PLUGIN_DEV=1``.

    ``consent`` sees the parsed manifest and its sha256 before anything is written and
    raises :class:`InstallError` to refuse, so a sideload asks for what a store install
    asks for. ``then`` is as for :func:`install_archive`.
    """
    manifest_bytes, manifest = _source_manifest(source, environ)
    if consent is not None:
        consent(manifest, sha256_hex(manifest_bytes))
    # Checked again as each file is opened, since nothing is read until it is staged.
    payload: dict[str, Opener] = {rel: functools.partial(_source_file, source, rel) for rel in manifest.files}
    total = sum(_source_size(source, rel) for rel in manifest.files)
    if total > MAX_UNPACKED_BYTES:  # before staging: no need to copy 512 MiB to learn this
        raise InstallError("too-large", f"the build is {total} bytes; the unpacked limit is {MAX_UNPACKED_BYTES}")
    _write_staged(root, manifest, manifest_bytes, payload, then, install_id)
    return manifest


def _source_size(source: Path, rel: str) -> int:
    """A listed source file's size for the up-front limit check; one that cannot be read fails when staged."""
    try:
        return (source / rel).stat().st_size
    except OSError:
        return 0


def read_installed_manifest(root: Path, plugin_id: str, version: str) -> PluginManifest:
    path = _contained(root, install_dir(root, plugin_id, version)) / MANIFEST_FILENAME
    try:
        manifest = parse_manifest(read_manifest_bytes(path))
    except NotRegularFileError as exc:  # a pipe or device in its place was put there, never installed
        raise InstallError("tampered", f"{plugin_id} {version}: {exc}") from exc
    except OSError as exc:
        raise InstallError("not-installed", f"{plugin_id} {version}: {exc}") from exc
    except ManifestError as exc:
        raise InstallError("bad-manifest", f"{plugin_id} {version}: {exc}") from exc
    # The blocklist and every caller judged the record's identity; never load another plugin under it.
    if (manifest.plugin_id, manifest.version) != (plugin_id, version):
        raise InstallError(
            "bad-manifest",
            f"{plugin_id} {version}: its folder holds {manifest.plugin_id} {manifest.version}",
        )
    return manifest


def _sweep_unlisted(base: Path, manifest: PluginManifest) -> None:
    """Drop bytecode caches, then refuse any file the manifest does not list.

    Python reads ``__pycache__/*.pyc`` before the source it was built from, so
    a planted .pyc would run unsigned code past the source hashes. Caches are
    rebuilt from the verified sources, so removing them costs one recompile.
    """
    for cache in sorted(base.rglob("__pycache__"), reverse=True):
        if cache.is_dir() and not cache.is_symlink():
            shutil.rmtree(cache)
    listed = set(manifest.files) | {MANIFEST_FILENAME}
    for path in base.rglob("*"):
        if path.is_dir() and not path.is_symlink():
            continue
        rel = path.relative_to(base).as_posix()
        if rel not in listed:
            raise InstallError("tampered", f"{rel} is in the installed copy but not in its manifest")


def verify_installed(root: Path, manifest: PluginManifest) -> None:
    """Re-hash every installed file and refuse extras. Raises InstallError('tampered', ...)."""
    # Before the sweep deletes caches: through a linked version folder it would delete outside root.
    base = _contained(root, install_dir(root, manifest.plugin_id, manifest.version))
    _sweep_unlisted(base, manifest)
    budget = MAX_UNPACKED_BYTES  # no install unpacks more, so a bigger payload changed after install
    for rel, digest in manifest.files.items():
        path = base / rel
        if path.is_symlink() or not path.is_file():
            raise InstallError("tampered", f"{rel} is missing from the installed copy")
        try:
            hashed = None if path.stat().st_size > budget else file_sha256(path, budget)
        except NotRegularFileError as exc:
            raise InstallError("tampered", f"{rel}: {exc}") from exc
        if hashed is None:
            raise InstallError("tampered", f"{rel} makes the installed copy larger than {MAX_UNPACKED_BYTES} bytes")
        if hashed[0] != digest:
            raise InstallError("tampered", f"{rel} changed after install")
        budget -= hashed[1]


def open_regular(path: Path) -> IO[bytes]:
    """``path`` opened for reading, refused as 'tampered' unless it is a regular file.

    Opened non-blocking and checked on the open descriptor, so a FIFO or
    device swapped in after install can neither hang the open or the first
    read nor be read at all.
    """
    try:
        return open_regular_file(path)
    except NotRegularFileError as exc:
        raise InstallError("tampered", str(exc)) from exc


def _binary(path: Path) -> IO[bytes]:
    return open_regular(path)


def snapshot_python(root: Path, manifest: PluginManifest, dest: Path) -> Path:
    """Copy the module's Python files into ``dest`` while hashing them; return the copy's ``python/apps``.

    The engine imports from this copy, so the code it runs is exactly the bytes
    hashed here, never a file swapped into the install tree after
    :func:`verify_installed` checked it. Raises InstallError('tampered', ...).
    """
    base = _contained(root, install_dir(root, manifest.plugin_id, manifest.version))
    left = MAX_UNPACKED_BYTES  # a file grown past this since the boot check is never copied whole
    for rel in manifest.files:
        if not rel.startswith("python/"):
            continue
        source = _contained(base, base / rel)
        if not source.is_file():
            raise InstallError("tampered", f"{rel} is missing from the installed copy")
        if source.stat().st_size > left:
            raise InstallError("tampered", f"{rel} changed after install: it passes the unpacked limit")
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("xb") as sink:
                left -= _streamed(manifest, rel, functools.partial(_binary, source), sink, limit=left)
        except InstallError as exc:
            raise InstallError("tampered", f"{rel} changed after install ({exc})") from exc
    return dest / "python" / "apps"


def receipt_archive_sha256(root: Path, plugin_id: str, version: str) -> str | None:
    """The archive SHA-256 the installed build's receipt names, or None when there is none to read.

    Unverified: it only decides whether the store offers a same-version
    rebuild. Installing that build verifies everything again.
    """
    index, _ = receipt_paths(root, plugin_id, version)
    try:
        payload = read_capped(index, MAX_INDEX_BYTES)
        if payload is None:  # larger than any signed index: unreadable, so the store offers the repair build
            return None
        raw = json.loads(payload)
        for entry in raw["plugins"]:
            if entry["manifest"]["id"] == plugin_id:
                sha = entry["archive_sha256"]
                return sha if isinstance(sha, str) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None


def check_app_version(manifest: PluginManifest, app_version: str) -> None:
    """Refuse a plugin that declares a newer ``min_app_version`` than this build."""
    if manifest.min_app_version is None:
        return
    needed = semver_key(manifest.min_app_version)
    try:
        running = parse_semver(app_version)
    except ValueError:
        running = None
    if running is None or running < needed:
        raise InstallError(
            "needs-newer-app",
            f"{manifest.name} needs Open DJ {manifest.min_app_version} or newer; this is {app_version}",
        )


def write_receipt(root: Path, manifest: PluginManifest, payload: bytes, signature: bytes) -> None:
    """Keep the signed index a store install came from, outside the plugin's own files."""
    index, sig = receipt_paths(root, manifest.plugin_id, manifest.version)
    _receipt_folder(root, manifest.plugin_id)  # a stray file there would fail every install of this plugin
    index.parent.mkdir(parents=True, exist_ok=True)
    _contained(root, index)
    write_atomic(index, payload)
    write_atomic(sig, signature)


@contextmanager
def receipt_written(root: Path, manifest: PluginManifest, payload: bytes, signature: bytes) -> Iterator[None]:
    """Write the receipt, and put back whatever it replaced if the writes or the block raise.

    The old receipt is first copied aside in one rename, so an install's ``then``
    that crashes part way is undone by :func:`recover_replacements` too. The copy stays until
    the install commits.
    """
    final = install_dir(root, manifest.plugin_id, manifest.version)
    backup = _receipt_backup(root, final)
    paths = receipt_paths(root, manifest.plugin_id, manifest.version)
    _contained(root, paths[0].parent)
    if not backup.exists():  # a backup already there is the older, still-uncommitted state
        partial = _aside(root, final, f"receipt-{uuid.uuid4().hex}")
        partial.mkdir(parents=True)
        for path, limit in zip(paths, (MAX_INDEX_BYTES, _MAX_SIGNATURE_BYTES), strict=True):
            saved = read_capped(path, limit) if path.is_file() else None
            if saved is not None:  # one past its cap can never verify, so it is not kept to be put back
                (partial / path.name).write_bytes(saved)
        os.replace(partial, backup)
    try:
        write_receipt(root, manifest, payload, signature)
        yield
    except BaseException:
        _restore_receipt(root, final)
        raise


def verify_receipt(
    root: Path, manifest: PluginManifest, channel: str, *, trusted: Mapping[str, str] | None = None
) -> None:
    """The installed manifest must be the one a trusted key signed. Raises 'tampered'."""
    label = f"{manifest.plugin_id} {manifest.version}"
    index, sig = receipt_paths(root, manifest.plugin_id, manifest.version)
    try:
        payload, signature = read_capped(index, MAX_INDEX_BYTES), read_capped(sig, _MAX_SIGNATURE_BYTES)
    except OSError as exc:
        raise InstallError("tampered", f"{label} has no signed install receipt ({exc})") from exc
    if payload is None or signature is None:
        raise InstallError("tampered", f"{label}: install receipt is larger than any signed index")
    try:
        entry = parse_index(payload, signature, channel, trusted=trusted).find(manifest.plugin_id)
    except CatalogError as exc:
        raise InstallError("tampered", f"{label}: install receipt does not verify ({exc})") from exc
    if entry is None or entry.manifest.to_wire() != manifest.to_wire():
        raise InstallError("tampered", f"{label}: installed manifest is not the one the store signed")


def sweep_unrecorded(root: Path, recorded: Mapping[str, str]) -> None:
    """Delete installed versions and receipts that no install record names.

    Run at boot, before anything loads: a version kept because it was running
    when it was updated or uninstalled is no longer in use, so it goes now.
    ``recorded`` maps each recorded plugin id to its recorded version.
    """
    ids = {
        child.name
        for base in (root, root / RECEIPTS_DIRNAME)
        if base.is_dir()
        for child in base.iterdir()
        if is_plugin_id(child.name)
    }  # a stray file too: it blocks a later install
    for plugin_id in sorted(ids):
        remove_installed(root, plugin_id, keep=[recorded[plugin_id]] if plugin_id in recorded else [])


#: Every call :func:`_clear_folder` makes through a directory descriptor is available here.
_CLEAR_BY_DESCRIPTOR = (
    shutil.rmtree.avoids_symlink_attacks
    and hasattr(os, "O_NOFOLLOW")
    and hasattr(os, "O_DIRECTORY")
    and {os.open, os.stat, os.unlink, os.rmdir} <= os.supports_dir_fd
    and os.scandir in os.supports_fd
)


def _clear_folder(folder: Path, keep: Callable[[str], bool]) -> None:
    """Remove every entry of ``folder`` that ``keep`` does not claim, then the folder once it is empty.

    Platform seam. Where the OS can (macOS, Linux), the folder is opened once
    without following a link and cleared through that descriptor, so a folder
    swapped for a link after its checks is refused, never walked: what is
    cleared is the folder that was validated. Elsewhere (Windows, where making a
    link needs a privilege) the entries are listed and removed by path. A plain
    file in the folder's place is left alone: there is nothing in it to clear.
    """
    if not _CLEAR_BY_DESCRIPTOR:
        _clear_by_path(folder, keep)
        return
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return
    except OSError as exc:  # a link in its place since the check: ELOOP, or ENOTDIR on Linux
        if isinstance(exc, NotADirectoryError) and not folder.is_symlink():
            return  # a plain file
        raise InstallError("unsafe-path", f"{folder.name} is not a real folder ({exc})") from exc
    try:
        empty = _clear_descriptor(fd, keep)
    finally:
        os.close(fd)
    if empty:
        os.rmdir(folder)  # refuses a link swapped in since, so nothing outside is touched


def _clear_descriptor(fd: int, keep: Callable[[str], bool]) -> bool:
    """Clear the open folder ``fd`` of what ``keep`` does not claim; True when it is left empty."""
    with os.scandir(fd) as entries:
        names = [entry.name for entry in entries]
    for name in names:
        if keep(name):
            continue
        if stat.S_ISDIR(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
            shutil.rmtree(name, dir_fd=fd)
        else:
            os.unlink(name, dir_fd=fd)  # a file or link: never what a link points at
    with os.scandir(fd) as entries:
        return next(entries, None) is None


def _clear_by_path(folder: Path, keep: Callable[[str], bool]) -> None:
    if not folder.is_dir() or folder.is_symlink():
        return
    for child in folder.iterdir():
        if not keep(child.name):
            _remove_path(child)
    if not any(folder.iterdir()):
        folder.rmdir()


def remove_installed(root: Path, plugin_id: str, keep: Iterable[str] = ()) -> None:
    """Delete every installed version of a plugin, and its receipt, except ``keep``."""
    kept = set(keep)
    _clear_folder(_folder_or_unlink(root, root / plugin_id), lambda name: name in kept)
    # A folder in a receipt's place is removed too: it would stop every retry here.
    _clear_folder(
        _folder_or_unlink(root, root / RECEIPTS_DIRNAME / plugin_id),
        lambda name: name.removesuffix(".sig").removesuffix(".index.json") in kept,
    )
