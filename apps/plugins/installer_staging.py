"""Atomic staging, zip unpack and crash recovery for plugin installs."""

from __future__ import annotations

import contextlib
import functools
import hashlib
import io
import os
import shutil
import stat
import uuid
import zipfile
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import IO

from apps.plugins.catalog import MAX_INDEX_BYTES, MAX_SIGNATURE_BYTES
from apps.plugins.manifest import (
    MANIFEST_FILENAME,
    ManifestError,
    PluginManifest,
    check_archive_path,
    is_plugin_id,
    parse_manifest,
    semver_key,
)
from apps.plugins.receipts import (
    RECEIPTS_DIRNAME,
    read_capped,
    receipt_paths,
)
from apps.plugins.regular import NotRegularFileError, open_regular_file
from apps.plugins.state import STATE_FILENAME, write_atomic

DEV_ENV: str = "MDT_PLUGIN_DEV"
MAX_ARCHIVE_BYTES: int = 256 * 1024 * 1024
MAX_UNPACKED_BYTES: int = 512 * 1024 * 1024
STAGING_DIRNAME: str = ".staging"
#: An install id is uuid4().hex (32 characters); a bigger ``.txn`` marker is not one.
_MAX_TOKEN_BYTES = 64
#: A receipt's signature file is held to the cap the catalog fetch applies.
_MAX_SIGNATURE_BYTES = MAX_SIGNATURE_BYTES


class InstallError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def dev_mode(environ: Mapping[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    return env.get(DEV_ENV) == "1"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: Path, limit: int) -> tuple[str, int] | None:
    """The file's sha256 and size, read in 1 MiB chunks, or None once it passes ``limit`` bytes.

    An installed file can be replaced by one of any size after install, and
    boot hashes it before the engine starts, so a huge one is never read whole.
    """
    digest, size = hashlib.sha256(), 0
    with open_regular_file(path) as handle:
        while chunk := handle.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                return None
            digest.update(chunk)
    return digest.hexdigest(), size


def install_dir(root: Path, plugin_id: str, version: str) -> Path:
    return root / plugin_id / version


def _contained(root: Path, path: Path) -> Path:
    """``path`` under ``root``, refused when any part below ``root`` is a symlink.

    The installer writes and deletes here; through a planted or stale link it
    would write or ``rmtree`` outside the plugins folder.
    """
    if root.is_symlink():  # every path below would resolve beneath the link's target and pass the check
        raise InstallError("unsafe-path", f"{root} is a symlink; refusing to write or delete through it")
    probe = path
    while probe != root:
        if probe.is_symlink():
            raise InstallError("unsafe-path", f"{probe} is a symlink; refusing to write or delete through it")
        if probe == probe.parent:
            raise InstallError("unsafe-path", f"{path} is not inside {root}")
        probe = probe.parent
    if not path.resolve().is_relative_to(root.resolve()):
        raise InstallError("unsafe-path", f"{path} resolves outside {root}")
    return path


#: Opens one payload file (a zip member or a sideload source file); read in chunks, never whole.
Opener = Callable[[], IO[bytes]]


def _check_listing(manifest: PluginManifest, present: Iterable[str]) -> None:
    listed = set(manifest.files)
    extra = sorted(set(present) - listed)
    missing = sorted(listed - set(present))
    if extra:
        raise InstallError("unlisted-file", f"file(s) not listed in the manifest: {extra[:5]}")
    if missing:
        raise InstallError("missing-file", f"file(s) listed but absent: {missing[:5]}")


def _streamed(
    manifest: PluginManifest,
    rel: str,
    opener: Opener,
    sink: IO[bytes] | None = None,
    *,
    limit: int = MAX_UNPACKED_BYTES,
) -> int:
    """Hash ``rel`` in chunks (copying them to ``sink``) and return its size.

    Raises 'too-large' once it passes ``limit`` bytes, so a file that grows
    while it is read never fills the disk, and 'hash-mismatch' unless it is
    the listed file.
    """
    hasher, size = hashlib.sha256(), 0
    with opener() as handle:
        while chunk := handle.read(1 << 16):
            size += len(chunk)
            if size > limit:
                raise InstallError("too-large", f"{rel} passes the {MAX_UNPACKED_BYTES}-byte unpacked limit")
            hasher.update(chunk)
            if sink is not None:
                sink.write(chunk)
    if hasher.hexdigest() != manifest.files[rel]:
        raise InstallError("hash-mismatch", f"{rel} does not match its sha256 in the manifest")
    return size


def _write_staged(
    root: Path,
    manifest: PluginManifest,
    manifest_bytes: bytes,
    payload: Mapping[str, Opener],
    then: Callable[[], None] | None,
    install_id: str | None,
) -> Path:
    staging = _contained(root, root / STAGING_DIRNAME / f"{manifest.plugin_id}-{uuid.uuid4().hex}")
    staging.mkdir(parents=True)
    try:
        (staging / MANIFEST_FILENAME).write_bytes(manifest_bytes)
        left = MAX_UNPACKED_BYTES  # boot refuses a bigger payload, so no install may commit one
        for rel, opener in payload.items():  # verified as it is written, so the bytes staged are the bytes hashed
            target = staging / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("wb") as sink:
                left -= _streamed(manifest, rel, opener, sink, limit=left)
        final = _contained(root, install_dir(root, manifest.plugin_id, manifest.version))
        final.parent.mkdir(parents=True, exist_ok=True)
        _contained(root, final)  # the parent just made, or one that was already there
        _commit(root, staging, final, then, install_id)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return final


def _aside(root: Path, final: Path, suffix: str) -> Path:
    """A path in the staging folder that belongs to one version's replacement."""
    plugin_id, version = final.parent.name, final.name
    return _contained(root, root / STAGING_DIRNAME / f"{plugin_id}@{version}.{suffix}")


def _previous(root: Path, final: Path) -> Path:
    """The old copy while its replacement lands; its presence means the replacement is open.

    Empty when there was no old copy, so an open replacement always leaves this
    folder for :func:`recover_replacements` to find.
    """
    return _aside(root, final, "previous")


def _folder_or_unlink(root: Path, path: Path) -> Path:
    """``path`` checked to stay under ``root``; a plain file in a plugin folder's place is unlinked.

    Left behind, it would make every later install of that plugin fail to
    create its folder. A link there is still refused, as everywhere else.
    """
    path = _contained(root, path)
    if path.is_file() and path != root / STATE_FILENAME:  # 'state.json' is a valid plugin id too
        path.unlink()
    return path


def _receipt_folder(root: Path, plugin_id: str) -> Path:
    """A plugin's receipt folder, with a plain file in its or the receipts root's place unlinked."""
    _folder_or_unlink(root, root / RECEIPTS_DIRNAME)
    return _folder_or_unlink(root, root / RECEIPTS_DIRNAME / plugin_id)


def _remove_path(path: Path) -> None:
    """Remove a real folder with its contents, or a file or link (never what a link points at)."""
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def _receipt_backup(root: Path, final: Path) -> Path:
    """The receipt files a replacement overwrote, copied here first so a crash can put them back."""
    return _aside(root, final, "receipt")


def _rollback(root: Path, final: Path) -> None:
    """Undo an open replacement: the old copy and the old receipt go back, the new ones go.

    The receipt goes back first: ``.previous`` marks the replacement open until the
    files are back too, so a crash part way through is rolled back again at boot.
    """
    _restore_receipt(root, final)
    previous = _previous(root, final)
    if final.exists():
        shutil.rmtree(final)
    if any(previous.iterdir()):
        final.parent.mkdir(parents=True, exist_ok=True)
        os.replace(previous, final)
    else:
        previous.rmdir()  # there was no old copy to put back


def _restore_receipt(root: Path, final: Path) -> None:
    backup = _receipt_backup(root, final)
    if not backup.is_dir():
        return
    paths = receipt_paths(root, final.parent.name, final.name)
    # A plain file in a receipt folder's place would stop this restore part way and strand the old copy.
    folder = _receipt_folder(root, final.parent.name)
    for path, limit in zip(paths, (MAX_INDEX_BYTES, _MAX_SIGNATURE_BYTES), strict=True):
        saved = backup / path.name
        if path.is_dir() and not path.is_symlink():
            _remove_path(path)  # a folder in a receipt file's place would stop the restore part way
        # A saved copy past its cap was never written by this installer and could never verify.
        data = read_capped(saved, limit) if saved.is_file() else None
        if data is not None:
            folder.mkdir(parents=True, exist_ok=True)
            write_atomic(path, data)
        else:
            path.unlink(missing_ok=True)  # the replacement added it; there was none before
    shutil.rmtree(backup)


def _finish(root: Path, final: Path) -> None:
    """Drop what a committed replacement kept aside."""
    shutil.rmtree(_receipt_backup(root, final), ignore_errors=True)
    with contextlib.suppress(OSError):  # a locked marker is cleared before the next replacement
        _aside(root, final, "txn").unlink(missing_ok=True)
    shutil.rmtree(_aside(root, final, "done"), ignore_errors=True)


def _clear_leftovers(root: Path, final: Path) -> None:
    """Remove what an earlier, committed replacement left aside, or refuse to start a new one.

    :func:`_finish` ignores errors so a committed install is never reported as
    failed. A receipt backup it could not remove would then be taken as this
    replacement's own, and a rollback would put that stale receipt back.
    """
    previous = _previous(root, final)
    stray = [previous] if previous.exists() and not previous.is_dir() else []  # a file marks no open replacement
    for path in (*stray, _receipt_backup(root, final), _aside(root, final, "txn"), _aside(root, final, "done")):
        try:
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()
        except OSError as exc:
            raise InstallError(
                "cleanup-pending",
                f"could not clear {path.name} from an earlier install; restart the engine first ({exc})",
            ) from exc


def _txn_token(txn: Path) -> str:
    """The install id a replacement wrote to its ``.txn`` marker, or "" for none.

    A marker that is not a short ASCII token cannot match any install record, so
    it reads as "no token" and the replacement is rolled back, never a boot crash.
    """
    if not txn.is_file():
        return ""
    try:
        with open_regular_file(txn) as handle:
            raw = handle.read(_MAX_TOKEN_BYTES + 1)
    except NotRegularFileError:  # swapped since the check; no token, so the replacement is rolled back
        return ""
    if len(raw) > _MAX_TOKEN_BYTES or not raw.isascii():
        return ""
    return raw.decode("ascii")


def _recover(root: Path, plugin_id: str, version: str, recorded_install_id: str | None) -> None:
    """Finish or undo a replacement a crash interrupted.

    ``.done`` means the commit point was reached, so the new copy stands. An open
    ``.previous`` is decided by the install record: if it already carries the
    install id this replacement wrote to ``.txn`` (the caller saved its record,
    then died before the rename), the replacement committed; otherwise the old
    copy and its receipt go back, even when the new copy was already renamed in.
    """
    final = install_dir(root, plugin_id, version)
    previous = _previous(root, final)
    txn = _aside(root, final, "txn")
    if previous.is_dir() and not _aside(root, final, "done").exists():
        token = _txn_token(txn)
        if token and token == recorded_install_id:
            os.replace(previous, _aside(root, final, "done"))
        else:
            _rollback(root, final)
    _finish(root, final)


def recover_replacements(root: Path, recorded: Mapping[str, tuple[str, str]]) -> dict[str, str]:
    """Finish or undo every replacement a crash interrupted. Run at boot, before anything is read.

    ``recorded`` maps each recorded plugin id to its (version, install id).
    Returns the plugins whose replacement could not be finished or undone, with
    why: their files and receipt may not match their record, so they must not load.
    """
    staging = _contained(root, root / STAGING_DIRNAME)  # a linked staging folder would delete outside root
    failed: dict[str, str] = {}
    if staging.is_file():  # corruption: a file in the folder's place would fail every later install
        staging.unlink()
    if not staging.is_dir():
        return failed
    for path in sorted(staging.iterdir()):
        if _cut_short(path.name):
            shutil.rmtree(_contained(root, path), ignore_errors=True)
            continue
        name, _, suffix = path.name.rpartition(".")
        plugin_id, at, version = name.partition("@")
        if not at or not is_plugin_id(plugin_id) or not _is_version(version):
            continue  # not a marker this installer wrote: '..' as a version would name the plugins folder itself
        if suffix not in {"previous", "done", "txn"}:  # a lone .txn is what a finished rollback left
            continue
        record = recorded.get(plugin_id)
        try:
            _recover(root, plugin_id, version, record[1] if record and record[0] == version else None)
        except (InstallError, OSError) as exc:  # a locked receipt on Windows, a planted link: retried next boot
            failed[plugin_id] = f"an interrupted update of {version} could not be finished or undone: {exc}"
    return failed


def _cut_short(name: str) -> bool:
    """True for a staging folder or receipt copy a crash cut short; nothing refers to either.

    Boot recovery runs before any install, so a ``<plugin-id>-<uuid>`` staging
    folder is never one a running install is still writing.
    """
    stem, dash, token = name.rpartition("-")
    if dash and is_plugin_id(stem) and len(token) == 32 and all(c in "0123456789abcdef" for c in token):
        return True
    marker, _, suffix = name.rpartition(".")
    plugin_id, at, version = marker.partition("@")
    return bool(at) and is_plugin_id(plugin_id) and _is_version(version) and suffix.startswith("receipt-")


def _is_version(value: str) -> bool:
    try:
        semver_key(value)
    except ManifestError:
        return False
    return True


def _open_replacement(root: Path, final: Path) -> bool:
    return _previous(root, final).is_dir() and not _aside(root, final, "done").exists()


def _commit(root: Path, staging: Path, final: Path, then: Callable[[], None] | None, install_id: str | None) -> None:
    """Rename the staged copy into place, keeping the old copy until the install has landed.

    The old copy is renamed aside, never deleted first, and kept until ``then``
    (the caller's receipt and state writes) succeeds. Renaming it to ``.done`` is
    the commit point: before it, a failure here puts the old copy and its receipt
    back, and after a crash :func:`recover_replacements` decides from the install
    record whether ``then`` finished. ``install_id`` is the id ``then`` records.
    """
    if _open_replacement(root, final):
        raise InstallError(
            "recovery-pending",
            f"an earlier install of {final.parent.name} {final.name} was interrupted; restart the engine first",
        )
    _clear_leftovers(root, final)
    txn = _aside(root, final, "txn")
    if install_id:
        write_atomic(txn, install_id.encode("utf-8"))
    previous = _previous(root, final)
    if final.exists() and not final.is_dir():
        final.unlink()  # a stray file in a version's place is no copy to keep, and rollback restores folders only
    if final.exists():
        os.replace(final, previous)
    else:
        previous.mkdir()
    try:
        os.replace(staging, final)
        if then is not None:
            then()
    except BaseException:
        _rollback(root, final)
        txn.unlink(missing_ok=True)
        raise
    try:
        os.replace(previous, _aside(root, final, "done"))
    except OSError:
        if then is None or not install_id:
            raise
        # The records already name this install, so it has landed: the next boot
        # finds the open .previous, matches .txn to the record, and commits it.
        return
    _finish(root, final)


def _zip_manifest(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    with zf.open(info) as handle:
        data = handle.read(MAX_INDEX_BYTES + 1)
    if len(data) > MAX_INDEX_BYTES:
        raise InstallError("bad-manifest", f"{MANIFEST_FILENAME} is larger than any signed index holds")
    return data


@contextmanager
def _opened_archive(archive: bytes) -> Iterator[tuple[bytes, PluginManifest, dict[str, Opener]]]:
    """The archive's manifest and an opener per listed member; members stay unread until opened."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(archive))
    except zipfile.BadZipFile as exc:
        raise InstallError("bad-archive", f"not a zip archive: {exc}") from exc
    with zf:
        manifest_bytes, payload = _read_zip(zf)
        try:
            manifest = parse_manifest(manifest_bytes)
        except ManifestError as exc:
            raise InstallError("bad-manifest", str(exc)) from exc
        _check_listing(manifest, payload)
        yield manifest_bytes, manifest, payload


def _read_zip(zf: zipfile.ZipFile) -> tuple[bytes, dict[str, Opener]]:
    manifest_bytes: bytes | None = None
    payload: dict[str, Opener] = {}
    total = 0
    for info in zf.infolist():
        if info.is_dir():
            continue
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode):
            raise InstallError("bad-archive", f"symlink entry refused: {info.filename}")
        total += info.file_size
        if total > MAX_UNPACKED_BYTES:
            raise InstallError("bad-archive", "archive unpacks past the size limit")
        if info.filename == MANIFEST_FILENAME:
            manifest_bytes = _zip_manifest(zf, info)
            continue
        try:
            check_archive_path(info.filename)
        except ManifestError as exc:
            raise InstallError("bad-archive", str(exc)) from exc
        if info.filename in payload:
            raise InstallError("bad-archive", f"duplicate entry {info.filename}")
        payload[info.filename] = functools.partial(zf.open, info)
    if manifest_bytes is None:
        raise InstallError("bad-archive", f"archive has no {MANIFEST_FILENAME}")
    return manifest_bytes, payload
