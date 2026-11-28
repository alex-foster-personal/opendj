"""Shared helpers for catalog-and-install plugin tests (split from test_catalog_and_install)."""

from __future__ import annotations

import io
import json
import os
import shutil
import stat
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from apps.plugins.catalog import (
    CatalogCache,
    CatalogError,
    CatalogFetchError,
    parse_index,
    read_bounded,
    read_channel,
)
from apps.plugins.installer import (
    InstallError,
    install_archive,
    install_dir,
    install_directory,
    read_installed_manifest,
    verify_installed,
    verify_receipt,
)
from apps.plugins.manifest import ManifestError, check_archive_path, parse_manifest
from tests.plugins.plugin_kit import (
    BASE,
    BuiltPlugin,
    LocalStore,
    module_plugin,
    restore_apps_path,  # noqa: F401  (autouse fixture)
    symlink_or_skip,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _read(store: LocalStore, root: Path, channel: str = "stable", **kw):
    return read_channel(channel, CatalogCache(root), fetch=store.fetch, base_url=BASE, trusted=store.trusted, **kw)


def _entry(store: LocalStore, tmp_path: Path):
    return _read(store, tmp_path / "cat").catalog.entries[0]


def _entry_for(archive: bytes, entry):
    import hashlib
    from dataclasses import replace

    return replace(entry, archive_sha256=hashlib.sha256(archive).hexdigest(), archive_size=len(archive))


_CRASH = """
import os, pickle, sys
from pathlib import Path
from apps.plugins.installer import install_archive, receipt_written
root, blob = Path(sys.argv[1]), pickle.loads(Path(sys.argv[2]).read_bytes())
def records():
    with receipt_written(root, blob["entry"].manifest, blob["payload"], blob["signature"]):
        if sys.argv[3] == "crash":
            os._exit(9)  # the process dies with the new copy renamed in and its records half written
install_archive(root, blob["archive"], blob["entry"], then=records, install_id="new-install")
"""

_LOAD_CAPPED = """
import resource, sys
from pathlib import Path
from apps.plugins.catalog import CatalogCache, CatalogError
limit = int(sys.argv[2])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole file now fails
try:
    CatalogCache(Path(sys.argv[1])).load("stable")
except CatalogError as exc:
    print(exc.code)
"""

_VERIFY_CAPPED = """
import pickle, resource, sys
from pathlib import Path
from apps.plugins.installer import InstallError, verify_receipt
blob = pickle.loads(Path(sys.argv[2]).read_bytes())
limit = int(sys.argv[3])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole receipt now fails
try:
    verify_receipt(Path(sys.argv[1]), blob["manifest"], "stable", trusted=blob["trusted"])
except InstallError as exc:
    print(exc.code)
"""

_ARCHIVE_SHA_CAPPED = """
import resource, sys
from pathlib import Path
from apps.plugins.installer import receipt_archive_sha256
limit = int(sys.argv[2])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole receipt now fails
print(receipt_archive_sha256(Path(sys.argv[1]), "opendj.test-mod", "1.0.0"))
"""

_STATE_CAPPED = """
import resource, sys
from pathlib import Path
from apps.plugins.state import PluginState, StateFileError, load_state, save_state
root, limit = Path(sys.argv[1]), int(sys.argv[2])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole file now fails


def attempt(step):
    try:
        step()
    except StateFileError as exc:
        print("refused" if "larger than" in str(exc) else exc)


attempt(lambda: print(load_state(root).labs_opt_in))
attempt(lambda: save_state(root, PluginState()))  # refused over a file that does not load, never overwritten
attempt(lambda: print(load_state(root).labs_opt_in))
"""

_PIPE_READERS = ["none", "manifest", "payload", "receipt", "state", "catalog-cache", "catalog-floor"]
