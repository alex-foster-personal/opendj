"""Cloud offload credentials set inside the app, so a Finder-launched engine has them (OFFLOAD-16557).

An app started from Finder inherits launchd's environment, so ``R2_*`` are never
in ``os.environ`` there. Each field resolves, in order:

1. app settings, ``<STATE_DIR>/cloud-offload.json`` (non-secret fields only:
   account id, access key id, audio bucket);
2. the login Keychain, service ``com.opendj.desktop.cloud-offload``, account =
   the env var name (the secret always lives here, and any other field may);
3. the process environment (a developer's ``doppler run``).

Written through ``PUT /api/v1/offload/credentials`` or ``opendj cloud configure``
(secret on stdin). The secret never goes into the settings file, a log, a repr,
an HTTP response or argv: Keychain writes go through ``security -i`` on stdin.

-Claude
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from apps.cloud.config import CloudConfig, missing_vars
from apps.shared import paths

ACCOUNT_ID = "R2_ACCOUNT_ID"
ACCESS_KEY_ID = "R2_ACCESS_KEY_ID"
SECRET_ACCESS_KEY = "R2_SECRET_ACCESS_KEY"
AUDIO_BUCKET = "MUSIC_DJ_AUDIO_BUCKET"

#: env var name -> settings file key, for the fields the settings file may hold.
SETTINGS_KEYS: dict[str, str] = {ACCOUNT_ID: "account_id", ACCESS_KEY_ID: "access_key_id", AUDIO_BUCKET: "bucket"}
FIELDS: tuple[str, ...] = (ACCOUNT_ID, ACCESS_KEY_ID, SECRET_ACCESS_KEY, AUDIO_BUCKET)

SETTINGS_FILENAME = "cloud-offload.json"
KEYCHAIN_SERVICE = "com.opendj.desktop.cloud-offload"
# Tests point this at a throwaway service so a developer's real credentials never leak in.
KEYCHAIN_SERVICE_ENV = "MDT_CLOUD_OFFLOAD_KEYCHAIN_SERVICE"
SECURITY_BIN = "/usr/bin/security"
SECURITY_NOT_FOUND = 44
# A locked or missing Keychain makes ``security`` block forever; fail fast instead.
SECURITY_TIMEOUT_S = 10.0

Source = Literal["settings", "keychain", "env", "unset"]


class CredentialsError(RuntimeError):
    """A settings or Keychain read/write failed for a reason other than "not set"."""


# ----- settings file ---------------------------------------------------------


def settings_path() -> Path:
    return paths.STATE_DIR / SETTINGS_FILENAME


def read_settings() -> dict[str, str]:
    path = settings_path()
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CredentialsError(f"{path} is not a JSON object")
    return {k: str(v) for k, v in data.items() if k in SETTINGS_KEYS.values() and isinstance(v, str) and v.strip()}


def _write_settings(values: Mapping[str, str]) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{SETTINGS_FILENAME}.")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(dict(values), fh, indent=2, sort_keys=True)
    os.replace(tmp, path)


# ----- keychain ----------------------------------------------------------------


def _service() -> str:
    return os.environ.get(KEYCHAIN_SERVICE_ENV, "").strip() or KEYCHAIN_SERVICE


def keychain_available() -> bool:
    return sys.platform == "darwin" and shutil.which(SECURITY_BIN) is not None


def _run_security(args: list[str], what: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """``security`` with a hard timeout; ``subprocess.run`` kills the child when it expires."""
    try:
        return subprocess.run(
            [SECURITY_BIN, *args], input=stdin, capture_output=True, text=True, check=False, timeout=SECURITY_TIMEOUT_S
        )
    except subprocess.TimeoutExpired as exc:
        raise CredentialsError(
            f"Keychain {what} timed out after {SECURITY_TIMEOUT_S:g} s: the Keychain may be locked or unavailable"
        ) from exc


def keychain_read(name: str) -> str | None:
    if not keychain_available():
        return None
    proc = _run_security(["find-generic-password", "-s", _service(), "-a", name, "-w"], f"read of {name}")
    if proc.returncode == SECURITY_NOT_FOUND:
        return None
    if proc.returncode != 0:
        raise CredentialsError(f"Keychain read of {name} failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout.strip() or None


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def keychain_write(name: str, value: str) -> None:
    """Create or replace the item; the value travels on stdin to ``security -i``, never argv."""
    if not keychain_available():
        raise CredentialsError(f"no macOS Keychain on this host: set {name} in the engine's environment instead")
    value = value.strip()
    if not value or "\n" in value or "\r" in value:
        raise CredentialsError(f"refusing to store a blank or multi-line {name}")
    line = f"add-generic-password -U -s {_quote(_service())} -a {_quote(name)} -w {_quote(value)}\n"
    proc = _run_security(["-i"], f"write of {name}", stdin=line)
    if proc.returncode != 0 or keychain_read(name) != value:
        raise CredentialsError(f"Keychain write of {name} failed ({proc.returncode})")


# ----- resolution --------------------------------------------------------------


@dataclass(frozen=True)
class Resolved:
    values: dict[str, str]
    sources: dict[str, Source]


def resolve(environ: Mapping[str, str] | None = None) -> Resolved:
    """Every field from settings, then Keychain, then ``environ`` (default ``os.environ``)."""
    env = os.environ if environ is None else environ
    settings = read_settings()
    values: dict[str, str] = {}
    sources: dict[str, Source] = {}
    for name in FIELDS:
        key = SETTINGS_KEYS.get(name)
        if key and settings.get(key):
            values[name], sources[name] = settings[key].strip(), "settings"
        elif value := keychain_read(name):
            values[name], sources[name] = value, "keychain"
        elif value := env.get(name, "").strip():
            values[name], sources[name] = value, "env"
        else:
            sources[name] = "unset"
    return Resolved(values, sources)


def resolved_environ(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """A copy of ``environ`` with every resolved field overlaid; what ``CloudConfig`` reads."""
    base = dict(os.environ if environ is None else environ)
    base.update(resolve(environ).values)
    return base


def load_config(environ: Mapping[str, str] | None = None) -> CloudConfig:
    """``CloudConfig`` over the resolved fields; raises ``MissingEnvError`` naming what is absent."""
    return CloudConfig.from_env(resolved_environ(environ))


def missing(environ: Mapping[str, str] | None = None) -> list[str]:
    """Names of the required R2 fields no source has; never values."""
    return missing_vars(resolved_environ(environ))


def update(
    *,
    account_id: str | None = None,
    access_key_id: str | None = None,
    bucket: str | None = None,
    secret_access_key: str | None = None,
) -> None:
    """Store non-secret fields in settings (blank clears) and the secret in the Keychain (None keeps it)."""
    settings = read_settings()
    for key, value in (("account_id", account_id), ("access_key_id", access_key_id), ("bucket", bucket)):
        if value is None:
            continue
        if value.strip():
            settings[key] = value.strip()
        else:
            settings.pop(key, None)
    if secret_access_key is not None:
        keychain_write(SECRET_ACCESS_KEY, secret_access_key)
    _write_settings(settings)


def status(environ: Mapping[str, str] | None = None) -> dict[str, object]:
    """Wire view: non-secret values with their source; the secret only as set/unset."""
    res = resolve(environ)
    fields: dict[str, dict[str, object]] = {}
    for name in FIELDS:
        entry: dict[str, object] = {"source": res.sources[name], "set": name in res.values}
        if name != SECRET_ACCESS_KEY:
            entry["value"] = res.values.get(name)
        fields[name] = entry
    return {"fields": fields, "keychain_available": keychain_available(), "settings_path": str(settings_path())}


__all__ = [
    "ACCESS_KEY_ID",
    "ACCOUNT_ID",
    "AUDIO_BUCKET",
    "FIELDS",
    "KEYCHAIN_SERVICE",
    "KEYCHAIN_SERVICE_ENV",
    "SECRET_ACCESS_KEY",
    "CredentialsError",
    "Resolved",
    "keychain_available",
    "keychain_read",
    "keychain_write",
    "load_config",
    "missing",
    "read_settings",
    "resolve",
    "resolved_environ",
    "settings_path",
    "status",
    "update",
]
