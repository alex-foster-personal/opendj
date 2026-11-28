"""Where SoundCloud app credentials and the user's tokens live (SC-16793).

Non-secret fields (client id, redirect URI, token expiry, the signed-in name) sit in
``<STATE_DIR>/soundcloud.json``. Secrets (client secret, access and refresh token)
sit in the login Keychain, service ``com.opendj.desktop.soundcloud``; a developer's
``doppler run`` may supply the app fields through the environment instead
(``OPENDJ_SOUNDCLOUD_CLIENT_ID`` / ``_CLIENT_SECRET`` / ``_REDIRECT_URI``).

A secret never reaches argv, a log, a repr or an HTTP answer: Keychain writes go
to ``security -i`` on stdin. A host with no Keychain fails with a reason, it does
not fall back to a plain file.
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
from typing import Any, Protocol

# ----- configuration ------------------------------------------------------
CLIENT_ID_ENV = "OPENDJ_SOUNDCLOUD_CLIENT_ID"
CLIENT_SECRET_ENV = "OPENDJ_SOUNDCLOUD_CLIENT_SECRET"
REDIRECT_URI_ENV = "OPENDJ_SOUNDCLOUD_REDIRECT_URI"
ACCESS_TOKEN = "SOUNDCLOUD_ACCESS_TOKEN"
REFRESH_TOKEN = "SOUNDCLOUD_REFRESH_TOKEN"
SETTINGS_FILENAME = "soundcloud.json"
KEYCHAIN_SERVICE = "com.opendj.desktop.soundcloud"
SECURITY_BIN = "/usr/bin/security"
SECURITY_NOT_FOUND = 44
SECURITY_TIMEOUT_S = 10.0
SETTINGS_KEYS: frozenset[str] = frozenset({"client_id", "redirect_uri", "expires_at", "username", "permalink_url"})


class StoreError(RuntimeError):
    """A settings or Keychain read/write failed for a reason other than "not set"."""


class SecretStore(Protocol):
    def get(self, name: str) -> str | None: ...
    def set(self, name: str, value: str) -> None: ...
    def delete(self, name: str) -> None: ...


# ----- keychain -------------------------------------------------------------
class KeychainStore:
    """macOS login Keychain, one generic password per name under :data:`KEYCHAIN_SERVICE`."""

    def __init__(self, service: str = KEYCHAIN_SERVICE) -> None:
        self.service = service

    def _run(self, args: list[str], what: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        if sys.platform != "darwin" or shutil.which(SECURITY_BIN) is None:
            raise StoreError(f"no macOS Keychain on this host for {what}: set {CLIENT_SECRET_ENV} in the environment")
        try:
            return subprocess.run(
                [SECURITY_BIN, *args],
                input=stdin,
                capture_output=True,
                text=True,
                check=False,
                timeout=SECURITY_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired as exc:
            raise StoreError(
                f"Keychain {what} timed out after {SECURITY_TIMEOUT_S:g} s; is the Keychain locked?"
            ) from exc

    def get(self, name: str) -> str | None:
        if sys.platform != "darwin":
            return None
        proc = self._run(["find-generic-password", "-s", self.service, "-a", name, "-w"], f"read of {name}")
        if proc.returncode == SECURITY_NOT_FOUND:
            return None
        if proc.returncode != 0:
            raise StoreError(f"Keychain read of {name} failed ({proc.returncode})")
        return proc.stdout.strip() or None

    def set(self, name: str, value: str) -> None:
        value = value.strip()
        if not value or "\n" in value or "\r" in value:
            raise StoreError(f"refusing to store a blank or multi-line {name}")
        quoted = [json.dumps(part) for part in (self.service, name, value)]
        line = f"add-generic-password -U -s {quoted[0]} -a {quoted[1]} -w {quoted[2]}\n"
        proc = self._run(["-i"], f"write of {name}", stdin=line)
        if proc.returncode != 0 or self.get(name) != value:
            raise StoreError(f"Keychain write of {name} failed ({proc.returncode})")

    def delete(self, name: str) -> None:
        proc = self._run(["delete-generic-password", "-s", self.service, "-a", name], f"delete of {name}")
        if proc.returncode not in (0, SECURITY_NOT_FOUND):
            raise StoreError(f"Keychain delete of {name} failed ({proc.returncode})")


# ----- settings file ----------------------------------------------------------
@dataclass(frozen=True)
class SettingsFile:
    path: Path

    def read(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise StoreError(f"{self.path} is not a JSON object")
        return {key: value for key, value in data.items() if key in SETTINGS_KEYS}

    def write(self, values: Mapping[str, Any]) -> None:
        unknown = set(values) - SETTINGS_KEYS
        if unknown:
            raise StoreError(f"not a SoundCloud settings key: {sorted(unknown)}")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=f".{self.path.name}.")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({k: v for k, v in values.items() if v is not None}, fh, indent=2, sort_keys=True)
        os.replace(tmp, self.path)

    def update(self, **changes: Any) -> dict[str, Any]:
        merged = {**self.read(), **changes}
        self.write(merged)
        return merged


# ----- resolved app credentials ----------------------------------------------
@dataclass(frozen=True)
class AppCredentials:
    client_id: str | None
    client_secret: str | None
    redirect_uri: str | None

    @property
    def missing(self) -> list[str]:
        pairs = (
            (CLIENT_ID_ENV, self.client_id),
            (CLIENT_SECRET_ENV, self.client_secret),
            (REDIRECT_URI_ENV, self.redirect_uri),
        )
        return [name for name, value in pairs if not value]


def resolve_app_credentials(
    settings: SettingsFile, secrets: SecretStore, environ: Mapping[str, str] | None = None
) -> AppCredentials:
    """Settings, then Keychain (the secret), then the environment; never a built-in value."""
    env = os.environ if environ is None else environ
    stored = settings.read()

    def _pick(stored_value: Any, env_name: str) -> str | None:
        if isinstance(stored_value, str) and stored_value.strip():
            return stored_value.strip()
        return env.get(env_name, "").strip() or None

    return AppCredentials(
        client_id=_pick(stored.get("client_id"), CLIENT_ID_ENV),
        client_secret=secrets.get(CLIENT_SECRET_ENV) or env.get(CLIENT_SECRET_ENV, "").strip() or None,
        redirect_uri=_pick(stored.get("redirect_uri"), REDIRECT_URI_ENV),
    )


__all__ = [
    "ACCESS_TOKEN",
    "CLIENT_ID_ENV",
    "CLIENT_SECRET_ENV",
    "KEYCHAIN_SERVICE",
    "REDIRECT_URI_ENV",
    "REFRESH_TOKEN",
    "SETTINGS_FILENAME",
    "AppCredentials",
    "KeychainStore",
    "SecretStore",
    "SettingsFile",
    "StoreError",
    "resolve_app_credentials",
]
