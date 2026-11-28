"""Unpack a plugin into ``<plugins-dir>/<id>/<version>/``, verified file by file.

Two ways in, one verification path:

* :func:`install_archive`: a zip downloaded from the URL a signed catalog
  entry names. The archive's sha256 must equal the signed ``archive_sha256``
  and its manifest must equal the signed manifest (PLUG-6522b).
* :func:`install_directory`: developer sideload from a local build directory,
  allowed only while ``MDT_PLUGIN_DEV=1`` (PLUG-6522g). Recorded as source
  ``sideload`` so the store labels it unsigned.

Either way the set of files must equal the manifest's ``files`` exactly
(nothing extra, nothing missing) with matching sha256, paths may not escape
the plugin directory, zip symlinks are refused, and the result is staged
then moved into place with ``os.replace`` so a failed install leaves nothing
half-written. :func:`verify_installed` repeats the hash check at every boot,
so a file edited after install refuses to load (PLUG-6522c).

The hashes it checks come from the installed manifest, which sits in the same
writable directory, so a store install also keeps the signed index it came
from as a receipt (``<plugins-dir>/receipts/<id>/<version>.index.json`` and
its ``.sig``). :func:`verify_receipt` re-checks that signature at boot and
requires the installed manifest to equal the signed one, so editing a file
and its manifest together still refuses to load.

Requirements (mini-PRD):
  * ✔︎ ✅ 🎯 an archive whose hash differs from the signed entry is refused
    before it is opened. [if] an unsigned archive is unpacked [then ⛔️]
  * ✔︎ ✅ 🎯 an extra file, a missing file or a changed byte is refused,
    naming the path. [if] a planted file installs [then ⛔️]
  * ✔︎ ✅ 🎯 a zip-slip path or a symlink entry is refused.
  * ✔︎ ✅ 🎯 a file changed after install fails verify_installed.
  * ✔︎ ✅ 🎯 a store install whose manifest no longer matches its signed
    receipt fails verify_receipt. [if] editing a file and its manifest
    together loads unsigned code [then ⛔️]
"""

from __future__ import annotations

from apps.plugins.installer_install import (  # noqa: F401
    _CLEAR_BY_DESCRIPTOR,
    _binary,
    _clear_by_path,
    _clear_descriptor,
    _clear_folder,
    _source_file,
    _source_manifest,
    _source_size,
    _sweep_unlisted,
    check_app_version,
    check_archive,
    install_archive,
    install_directory,
    open_regular,
    preview_directory,
    read_installed_manifest,
    receipt_archive_sha256,
    receipt_written,
    remove_installed,
    snapshot_python,
    sweep_unrecorded,
    verify_installed,
    verify_receipt,
    write_receipt,
)
from apps.plugins.installer_staging import (  # noqa: F401
    _MAX_SIGNATURE_BYTES,
    _MAX_TOKEN_BYTES,
    DEV_ENV,
    MAX_ARCHIVE_BYTES,
    MAX_UNPACKED_BYTES,
    STAGING_DIRNAME,
    InstallError,
    Opener,
    _aside,
    _check_listing,
    _clear_leftovers,
    _commit,
    _contained,
    _cut_short,
    _finish,
    _folder_or_unlink,
    _is_version,
    _open_replacement,
    _opened_archive,
    _previous,
    _read_zip,
    _receipt_backup,
    _receipt_folder,
    _recover,
    _remove_path,
    _restore_receipt,
    _rollback,
    _streamed,
    _txn_token,
    _write_staged,
    _zip_manifest,
    dev_mode,
    file_sha256,
    install_dir,
    recover_replacements,
    sha256_hex,
)

# Re-export manifest/receipt constants tests and callers reach through this module.
from apps.plugins.manifest import MANIFEST_FILENAME  # noqa: F401
from apps.plugins.receipts import RECEIPTS_DIRNAME  # noqa: F401
