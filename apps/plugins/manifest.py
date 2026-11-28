"""``opendj-plugin.json``: what a plugin is, parsed strictly.

Every rule a reviewer would otherwise have to remember is a parse error here,
so a bad manifest is refused when it is READ (catalog refresh, install,
sideload, boot), never discovered when its code runs:

* third-party plugins are data-only (``docs/security/plugin-store-scanning.md``:
  "Python backends, native code: no"); a third-party manifest with ``python``
  or ``ui`` is refused (PLUG-6522c);
* tier 3 (odj-private issue #5) is refused outright: it never ships in any
  index (PLUG-6522d);
* tier 2 (works with outside services or content whose terms may limit use)
  must be in the ``labs`` channel and must carry a ``notice`` the store shows,
  labeled "Third-party terms", before install (PLUG-6522d). Write the notice as
  facts: which service or content, and that its terms may limit use. Never
  call it "gray area", never judge its legality.
* every file in the archive is pinned by sha256 in ``files``, and every
  path the manifest names (python packages, the UI entry) must be one of them.

The manifest itself is NOT listed in ``files``: it is the thing that lists
them, and the signed catalog pins the manifest's own hash instead.

Requirements (mini-PRD):
  * ✔︎ ✅ 🎯 an unknown key, a missing key or a wrong type is refused, naming
    the key. [if] a typo'd key is ignored [then ⛔️]
  * ✔︎ ✅ 🎯 third-party + python or ui is refused.
    [if] a third-party manifest can declare Python [then ⛔️]
  * ✔︎ ✅ 🎯 tier 3 is refused; tier 2 outside labs or without a notice is
    refused. [if] a tier-2 module reaches the stable channel [then ⛔️]
  * ✔︎ ✅ 🎯 a path outside the archive (absolute, ``..``, backslash) is
    refused. [if] a manifest can name ``../../x`` [then ⛔️]
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, TypeGuard

from apps.plugins.state import STATE_FILENAME
from apps.shared.semver import Semver, parse_semver

MANIFEST_FILENAME: str = "opendj-plugin.json"
SCHEMA_VERSION: int = 1

TRUST_CLASSES: tuple[str, ...] = ("first-party", "third-party")
KINDS: tuple[str, ...] = ("module", "data")
CHANNELS: tuple[str, ...] = ("stable", "labs")
CAPABILITY_KINDS: tuple[str, ...] = (
    "API",
    "MCP",
    "browser-only",
    "public browse",
    "trial",
    "unavailable",
)
ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
#: Tiers from the odj-private issue #5 rule. 3 is deliberately absent.
ALLOWED_TIERS: tuple[int, ...] = (0, 1, 2)
#: Tier 2 must ship in labs with a third-party terms notice the user acknowledges.
TERMS_NOTICE_TIER: int = 2

#: Lowercase dotted id, e.g. ``opendj.b2b-link``. Doubles as a directory name,
#: so it can never contain a path separator or start with a dot.
_ID_RE = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)+$")
#: The longest id (and other matched field) a manifest may carry; an id is a folder name.
_MAX_ID_LENGTH = 64
_SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
#: A python package name a module adds under ``apps.``.
_PKG_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
#: An API path prefix a module may register routes under, e.g. ``/link``.
_PREFIX_RE = re.compile(r"^/[a-z0-9][a-z0-9_-]*$")
#: A UI slot name, e.g. ``topbar.end``.
#: The one folder whose files the engine serves to the browser.
UI_DIR = "ui/"
_SLOT_RE = re.compile(r"^[a-z][a-z0-9-]*(?:\.[a-z][a-z0-9-]*)+$")
_PERMISSION_RE = re.compile(r"^[a-z][a-z-]*:[a-z0-9*.:-]+$")
#: Most permissions a manifest may declare, and the longest one. A state record holds the granted
#: list, so these bound the record (and so the state file) by the number of installs (PLUG-6522f).
MAX_PERMISSIONS = 32
MAX_PERMISSION_LENGTH = 64

_REQUIRED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "id",
        "name",
        "version",
        "summary",
        "publisher",
        "trust",
        "kind",
        "tier",
        "channel",
        "license",
        "permissions",
        "files",
    }
)
_OPTIONAL_KEYS: frozenset[str] = frozenset({"notice", "min_app_version", "python", "ui", "homepage", "provider"})
_PYTHON_KEYS: frozenset[str] = frozenset({"packages", "register", "requires", "api_prefixes"})
_UI_KEYS: frozenset[str] = frozenset({"entry", "slots"})
_PROVIDER_KEYS: frozenset[str] = frozenset({"capability_kind", "credential_env", "terms_url", "provenance_fields"})


class ManifestError(ValueError):
    """A manifest that cannot be trusted as written. The message names the key."""


@dataclass(frozen=True)
class PythonEntry:
    """The Python half of a first-party module.

    ``packages`` are added under ``apps.`` (``apps.b2b_pairing``), so code
    developed in this repository keeps its import paths when it moves into a
    module. ``register`` is ``"<module>:<function>"`` and is called with a
    :class:`apps.plugins.host.PluginHost`. ``requires`` are import names that
    must already be importable in the engine (the module cannot install
    dependencies). ``api_prefixes`` bound where its routes may mount.
    """

    packages: tuple[str, ...]
    register: str
    requires: tuple[str, ...]
    api_prefixes: tuple[str, ...]


@dataclass(frozen=True)
class UiEntry:
    """An ES module the store serves and the SPA imports into named slots."""

    entry: str
    slots: tuple[str, ...]


@dataclass(frozen=True)
class ProviderEntry:
    """How a music-intelligence provider may be used; never carries a secret value."""

    capability_kind: str
    credential_env: str | None = None
    terms_url: str | None = None
    provenance_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class PluginManifest:
    plugin_id: str
    name: str
    version: str
    summary: str
    publisher: str
    trust: str
    kind: str
    tier: int
    channel: str
    license: str
    permissions: tuple[str, ...]
    files: dict[str, str]
    notice: str | None = None
    min_app_version: str | None = None
    homepage: str | None = None
    python: PythonEntry | None = None
    ui: UiEntry | None = None
    provider: ProviderEntry | None = None

    @property
    def needs_terms_notice(self) -> bool:
        return self.tier == TERMS_NOTICE_TIER

    @property
    def notice_sha256(self) -> str:
        """The digest of the exact notice text, recorded when a user accepts it; empty without one."""
        return hashlib.sha256(self.notice.encode("utf-8")).hexdigest() if self.notice is not None else ""

    def to_wire(self) -> dict[str, Any]:
        """The JSON shape, round-trippable through :func:`parse_manifest`."""
        out: dict[str, Any] = {
            "schema": SCHEMA_VERSION,
            "id": self.plugin_id,
            "name": self.name,
            "version": self.version,
            "summary": self.summary,
            "publisher": self.publisher,
            "trust": self.trust,
            "kind": self.kind,
            "tier": self.tier,
            "channel": self.channel,
            "license": self.license,
            "permissions": list(self.permissions),
            "files": dict(sorted(self.files.items())),
        }
        optional = {
            "notice": self.notice,
            "min_app_version": self.min_app_version,
            "homepage": self.homepage,
        }
        out.update({key: value for key, value in optional.items() if value is not None})
        if self.python is not None:
            out["python"] = {
                "packages": list(self.python.packages),
                "register": self.python.register,
                "requires": list(self.python.requires),
                "api_prefixes": list(self.python.api_prefixes),
            }
        if self.ui is not None:
            out["ui"] = {"entry": self.ui.entry, "slots": list(self.ui.slots)}
        if self.provider is not None:
            wire: dict[str, Any] = {
                "capability_kind": self.provider.capability_kind,
                "provenance_fields": list(self.provider.provenance_fields),
            }
            if self.provider.credential_env is not None:
                wire["credential_env"] = self.provider.credential_env
            if self.provider.terms_url is not None:
                wire["terms_url"] = self.provider.terms_url
            out["provider"] = wire
        return out


def _need(raw: dict[str, Any], key: str, kind: type, where: str = "") -> Any:
    value = raw.get(key)
    # bool is an int subclass; a tier of `true` is not a tier.
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise ManifestError(f"{where}{key!r} must be {kind.__name__}, got {type(value).__name__}")
    return value


def _text(raw: dict[str, Any], key: str, *, max_len: int = 200) -> str:
    value = _need(raw, key, str)
    if not value.strip():
        raise ManifestError(f"{key!r} must not be blank")
    if len(value) > max_len:
        raise ManifestError(f"{key!r} is longer than {max_len} characters")
    return value


def _str_list(value: Any, key: str, pattern: re.Pattern[str] | None = None) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ManifestError(f"{key!r} must be a list of strings")
    if len(set(value)) != len(value):
        raise ManifestError(f"{key!r} lists a value twice")
    if pattern is not None:
        for item in value:
            if not pattern.fullmatch(item):
                raise ManifestError(f"{key!r} entry {item!r} is not a valid value")
    return tuple(value)


def _permissions(value: Any) -> tuple[str, ...]:
    """The permissions a plugin asks for, bounded in count and length (the state record is their only copy)."""
    permissions = _str_list(value, "permissions", _PERMISSION_RE)
    if len(permissions) > MAX_PERMISSIONS:
        raise ManifestError(f"'permissions' lists {len(permissions)} entries, past the {MAX_PERMISSIONS} allowed")
    for item in permissions:
        if len(item) > MAX_PERMISSION_LENGTH:
            raise ManifestError(f"'permissions' entry {item[:20]!r}... is longer than {MAX_PERMISSION_LENGTH}")
    return permissions


#: Longest name or relative path a plugin file may have. Filesystems cap one name
#: at 255 bytes or UTF-16 units, and the install folder (data dir, plugin id,
#: version) is in front of the whole path, which Windows caps near 260 characters
#: unless long paths are on; these leave room for both.
MAX_NAME_BYTES = 100
MAX_PATH_BYTES = 160

#: Names Windows reserves for devices in any folder, with or without an extension.
_WINDOWS_DEVICES = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$"}
    | {f"{dev}{n}" for dev in ("com", "lpt") for n in (*"123456789", "\u00b9", "\u00b2", "\u00b3")}
)
_WINDOWS_FORBIDDEN = frozenset('<>"|?*') | {chr(c) for c in range(32)}


# Names in the plugins folder that match the id pattern but are the store's own files.
# Each install lives at <plugins>/<id>, so an id like these could never be installed.
_RESERVED_IDS: frozenset[str] = frozenset({STATE_FILENAME})


def _is_windows_device(name: str) -> bool:
    """Whether Windows reads ``name`` as a device, which it does whatever the extension."""
    return name.split(".", 1)[0].rstrip(" ").casefold() in _WINDOWS_DEVICES


def _check_portable_name(path: str, part: str) -> None:
    """A name every supported filesystem stores as written, so a signed file installs everywhere."""
    if any(ch in _WINDOWS_FORBIDDEN for ch in part):
        raise ManifestError(f"file path {path!r} has a character Windows does not allow in names")
    # Windows drops trailing dots and spaces, so "a.js." would land on "a.js".
    if part.endswith((".", " ")):
        raise ManifestError(f"file path {path!r} has a name ending in a dot or space")
    if _is_windows_device(part):
        raise ManifestError(f"file path {path!r} uses a name Windows reserves for a device")
    if len(part.encode("utf-8")) > MAX_NAME_BYTES:
        raise ManifestError(f"file path {path!r} has a name longer than {MAX_NAME_BYTES} bytes")


def check_archive_path(path: str) -> str:
    """Refuse anything that could land outside the plugin's own directory."""
    # ":" also refuses a Windows drive ("C:x", "C:/x"), which a POSIX check
    # reads as relative but Path(staging) / rel resolves outside staging.
    if not path or any(ch in path for ch in ("\\", "\x00", ":")):
        raise ManifestError(f"file path {path!r} is not a plain relative path")
    pure = PurePosixPath(path)
    if pure.is_absolute() or any(part in ("", ".", "..") for part in path.split("/")):
        raise ManifestError(f"file path {path!r} escapes the plugin directory")
    if len(path.encode("utf-8")) > MAX_PATH_BYTES:
        raise ManifestError(f"file path {path!r} is longer than {MAX_PATH_BYTES} bytes")
    for part in path.split("/"):
        _check_portable_name(path, part)
    if path == MANIFEST_FILENAME:
        raise ManifestError(f"{MANIFEST_FILENAME} must not list itself in 'files'; the catalog pins it")
    return path


def _parse_files(value: Any) -> dict[str, str]:
    if not isinstance(value, dict) or not value:
        raise ManifestError("'files' must be a non-empty object of path -> sha256")
    files: dict[str, str] = {}
    for path, digest in value.items():
        check_archive_path(path)
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            raise ManifestError(f"'files' entry {path!r} needs a lowercase sha256 hex digest")
        files[path] = digest
    _refuse_colliding_paths(files)
    return files


def _fold(path: str) -> str:
    # Default macOS and Windows filesystems ignore case and macOS also folds
    # Unicode normalization, so two names that fold together are one file there.
    return unicodedata.normalize("NFC", path).casefold()


def _refuse_colliding_paths(files: Mapping[str, str]) -> None:
    """Every listed file must get its own place on every supported filesystem."""
    seen: dict[str, str] = {_fold(MANIFEST_FILENAME): MANIFEST_FILENAME}
    for path in files:
        folded = _fold(path)
        if folded in seen:
            raise ManifestError(
                f"file paths {seen[folded]!r} and {path!r} name the same file on case-insensitive filesystems"
            )
        seen[folded] = path
    for path in files:
        parts = _fold(path).split("/")
        for depth in range(1, len(parts)):
            parent = "/".join(parts[:depth])
            if parent in seen:
                raise ManifestError(f"file {seen[parent]!r} is also a directory of {path!r}")


def _python_packages(value: dict[str, Any], files: dict[str, str]) -> tuple[str, ...]:
    packages = _str_list(value["packages"], "python.packages", _PKG_RE)
    if not packages:
        raise ManifestError("'python.packages' must name at least one package")
    for pkg in packages:
        init = f"python/apps/{pkg}/__init__.py"
        if init not in files:
            raise ManifestError(f"'python.packages' names {pkg!r} but 'files' has no {init}")
    # The loader appends python/apps to the apps package path, so a file in an
    # undeclared package would become importable without anyone declaring it.
    allowed_roots = tuple(f"python/apps/{pkg}/" for pkg in packages)
    for path in files:
        if path.startswith("python/") and not path.startswith(allowed_roots):
            raise ManifestError(f"file {path!r} is under python/ but outside every declared package")
    return packages


def _python_register(value: dict[str, Any], packages: tuple[str, ...]) -> str:
    register = _need(value, "register", str, "python.")
    module, sep, func = register.partition(":")
    if not sep or not func.isidentifier() or not module:
        raise ManifestError("'python.register' must be '<module>:<function>'")
    if not any(module == f"apps.{p}" or module.startswith(f"apps.{p}.") for p in packages):
        raise ManifestError(f"'python.register' module {module!r} is not inside the module's own packages")
    return register


def _parse_python(value: Any, files: dict[str, str]) -> PythonEntry:
    if not isinstance(value, dict):
        raise ManifestError("'python' must be an object")
    unknown = set(value) - _PYTHON_KEYS
    missing = _PYTHON_KEYS - set(value)
    if unknown or missing:
        raise ManifestError(f"'python' keys wrong: unknown {sorted(unknown)}, missing {sorted(missing)}")
    packages = _python_packages(value, files)
    register = _python_register(value, packages)
    requires = _str_list(value["requires"], "python.requires", _PKG_RE)
    prefixes = _str_list(value["api_prefixes"], "python.api_prefixes", _PREFIX_RE)
    return PythonEntry(packages, register, requires, prefixes)


def _provenance_fields(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ManifestError("'provider.provenance_fields' must be a list of non-blank strings")
    if len(set(value)) != len(value):
        raise ManifestError("'provider.provenance_fields' lists a value twice")
    return tuple(v.strip() for v in value)


def _parse_provider(value: Any) -> ProviderEntry:
    if not isinstance(value, dict):
        raise ManifestError("'provider' must be an object")
    unknown = set(value) - _PROVIDER_KEYS
    missing = {"capability_kind", "provenance_fields"} - set(value)
    if unknown or missing:
        raise ManifestError(f"'provider' keys wrong: unknown {sorted(unknown)}, missing {sorted(missing)}")
    kind = _need(value, "capability_kind", str, "provider.")
    if kind not in CAPABILITY_KINDS:
        raise ManifestError(f"'provider.capability_kind' must be one of {list(CAPABILITY_KINDS)}, got {kind!r}")
    credential_env = value.get("credential_env")
    if credential_env is not None and (
        not isinstance(credential_env, str) or not ENV_NAME_RE.fullmatch(credential_env)
    ):
        raise ManifestError("'provider.credential_env' must be an uppercase env var name like CYANITE_API_KEY")
    terms_url = value.get("terms_url")
    if terms_url is not None and (not isinstance(terms_url, str) or not terms_url.startswith("https://")):
        raise ManifestError("'provider.terms_url' must be an https:// URL when present")
    if kind in ("API", "MCP", "browser-only", "trial") and credential_env is None:
        raise ManifestError(f"a provider with capability_kind {kind!r} must name 'credential_env'")
    return ProviderEntry(kind, credential_env, terms_url, _provenance_fields(value["provenance_fields"]))


def _parse_ui(value: Any, files: dict[str, str]) -> UiEntry:
    if not isinstance(value, dict):
        raise ManifestError("'ui' must be an object")
    unknown = set(value) - _UI_KEYS
    missing = _UI_KEYS - set(value)
    if unknown or missing:
        raise ManifestError(f"'ui' keys wrong: unknown {sorted(unknown)}, missing {sorted(missing)}")
    entry = _need(value, "entry", str, "ui.")
    # Only files under ui/ are served to the browser, so an entry anywhere else could never mount.
    if entry not in files or not entry.endswith(".js") or not entry.startswith(UI_DIR):
        raise ManifestError(f"'ui.entry' {entry!r} must be a .js file under {UI_DIR} listed in 'files'")
    slots = _str_list(value["slots"], "ui.slots", _SLOT_RE)
    if not slots:
        raise ManifestError("'ui.slots' must name at least one slot")
    return UiEntry(entry, slots)


def _check_keys(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ManifestError("a manifest must be a JSON object")
    unknown = set(raw) - _REQUIRED_KEYS - _OPTIONAL_KEYS
    if unknown:
        raise ManifestError(f"unknown manifest key(s): {sorted(unknown)}")
    missing = _REQUIRED_KEYS - set(raw)
    if missing:
        raise ManifestError(f"missing manifest key(s): {sorted(missing)}")
    if _need(raw, "schema", int) != SCHEMA_VERSION:
        raise ManifestError(f"'schema' must be {SCHEMA_VERSION}, got {raw['schema']!r}")
    return raw


def _matching(raw: dict[str, Any], key: str, pattern: re.Pattern[str], hint: str) -> str:
    value = _need(raw, key, str)
    if not pattern.fullmatch(value) or len(value) > _MAX_ID_LENGTH:
        raise ManifestError(f"{key!r} {value!r} {hint}")
    return value


def _one_of(raw: dict[str, Any], key: str, allowed: tuple[str, ...]) -> str:
    value = _need(raw, key, str)
    if value not in allowed:
        raise ManifestError(f"{key!r} must be one of {allowed}, got {value!r}")
    return value


def _tier_and_notice(raw: dict[str, Any], channel: str) -> tuple[int, str | None]:
    tier = _need(raw, "tier", int)
    if tier not in ALLOWED_TIERS:
        raise ManifestError(
            f"'tier' {tier} is not distributable: tier 3 never ships in any index "
            "(odj-private issue #5); allowed tiers are 0, 1, 2"
        )
    notice = raw.get("notice")
    if notice is not None and (not isinstance(notice, str) or not notice.strip()):
        raise ManifestError("'notice' must be non-blank text when present")
    if tier == TERMS_NOTICE_TIER and channel != "labs":
        raise ManifestError("a tier-2 plugin must be in the 'labs' channel")
    if tier == TERMS_NOTICE_TIER and notice is None:
        raise ManifestError("a tier-2 plugin must carry a 'notice'")
    return tier, notice


_CYANITE_PLUGIN_ID = "opendj.cyanite"
_CYANITE_PROVENANCE_FIELDS = ("provider", "model_version", "observed_at")


def _validate_cyanite_provider(plugin_id: str, provider: ProviderEntry | None) -> None:
    if plugin_id != _CYANITE_PLUGIN_ID or provider is None:
        return
    missing = set(_CYANITE_PROVENANCE_FIELDS) - set(provider.provenance_fields)
    if missing:
        raise ManifestError(f"'provider.provenance_fields' for {_CYANITE_PLUGIN_ID} must include {sorted(missing)}")
    if provider.credential_env != "CYANITE_API_KEY":
        raise ManifestError(f"'provider.credential_env' for {_CYANITE_PLUGIN_ID} must be CYANITE_API_KEY")
    if provider.capability_kind != "API":
        raise ManifestError(f"'provider.capability_kind' for {_CYANITE_PLUGIN_ID} must be API")


_EPIDEMIC_PLUGIN_ID = "opendj.epidemic-sound"
_EPIDEMIC_PROVENANCE_FIELDS = ("provider", "model_version", "observed_at", "catalog_track_id")
_EPIDEMIC_DOCS_URL = "https://developers.epidemicsound.com/"


def _validate_epidemic_provider(plugin_id: str, provider: ProviderEntry | None) -> None:
    if plugin_id != _EPIDEMIC_PLUGIN_ID or provider is None:
        return
    missing = set(_EPIDEMIC_PROVENANCE_FIELDS) - set(provider.provenance_fields)
    if missing:
        raise ManifestError(f"'provider.provenance_fields' for {_EPIDEMIC_PLUGIN_ID} must include {sorted(missing)}")
    if provider.credential_env != "EPIDEMIC_SOUND_API_KEY":
        raise ManifestError(f"'provider.credential_env' for {_EPIDEMIC_PLUGIN_ID} must be EPIDEMIC_SOUND_API_KEY")
    if provider.capability_kind != "API":
        raise ManifestError(f"'provider.capability_kind' for {_EPIDEMIC_PLUGIN_ID} must be API")
    if provider.terms_url != _EPIDEMIC_DOCS_URL:
        raise ManifestError(f"'provider.terms_url' for {_EPIDEMIC_PLUGIN_ID} must be {_EPIDEMIC_DOCS_URL}")


def _check_code(trust: str, kind: str, python: PythonEntry | None, ui: UiEntry | None) -> None:
    has_code = python is not None or ui is not None
    if trust == "third-party" and has_code:
        raise ManifestError(
            "third-party plugins are data-only until the plugin sandbox exists "
            "(docs/security/plugin-store-scanning.md); 'python' and 'ui' are refused"
        )
    if kind == "data" and has_code:
        raise ManifestError("a 'data' plugin carries no 'python' or 'ui' code")
    if kind == "module" and not has_code:
        raise ManifestError("a 'module' plugin must declare 'python', 'ui', or both")


def _optional_text(raw: dict[str, Any], key: str, valid: Callable[[str], bool], hint: str) -> str | None:
    value = raw.get(key)
    if value is not None and (not isinstance(value, str) or not valid(value)):
        raise ManifestError(f"{key!r} {hint}")
    return value


def manifest_from_dict(raw: Any) -> PluginManifest:
    """Validate an already-decoded manifest. See the module docstring for rules."""
    raw = _check_keys(raw)
    plugin_id = _matching(raw, "id", _ID_RE, "must be lowercase dotted or dashed, e.g. 'opendj.b2b-link'")
    if _is_windows_device(plugin_id):  # the id is a folder name on every platform
        raise ManifestError(f"'id' {plugin_id!r} starts with a name Windows reserves for a device")
    if plugin_id in _RESERVED_IDS:
        raise ManifestError(f"'id' {plugin_id!r} is a name the plugins folder keeps for itself")
    version = _matching(raw, "version", _SEMVER_RE, "is not semver")
    semver_key(version)  # the strict parser too: `1.0.0-01` passes the pattern, not SemVer
    trust = _one_of(raw, "trust", TRUST_CLASSES)
    kind = _one_of(raw, "kind", KINDS)
    channel = _one_of(raw, "channel", CHANNELS)
    tier, notice = _tier_and_notice(raw, channel)
    files = _parse_files(raw["files"])
    python = _parse_python(raw["python"], files) if "python" in raw else None
    ui = _parse_ui(raw["ui"], files) if "ui" in raw else None
    provider = _parse_provider(raw["provider"]) if "provider" in raw else None
    _check_code(trust, kind, python, ui)
    _validate_cyanite_provider(plugin_id, provider)
    _validate_epidemic_provider(plugin_id, provider)
    return PluginManifest(
        plugin_id=plugin_id,
        name=_text(raw, "name", max_len=60),
        version=version,
        summary=_text(raw, "summary", max_len=280),
        publisher=_text(raw, "publisher", max_len=80),
        trust=trust,
        kind=kind,
        tier=tier,
        channel=channel,
        license=_text(raw, "license", max_len=60),
        permissions=_permissions(raw["permissions"]),
        files=files,
        notice=notice,
        min_app_version=_optional_text(raw, "min_app_version", _is_semver, "must be semver"),
        homepage=_optional_text(raw, "homepage", lambda v: v.startswith("https://"), "must be an https:// URL"),
        python=python,
        ui=ui,
        provider=provider,
    )


def parse_manifest(data: bytes) -> PluginManifest:
    """Decode and validate manifest bytes."""
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ManifestError(f"{MANIFEST_FILENAME} is not valid UTF-8 JSON: {exc}") from exc
    return manifest_from_dict(raw)


def is_plugin_id(value: str) -> bool:
    """Whether ``value`` is a valid plugin id, by the rule manifests are held to."""
    return (
        len(value) <= _MAX_ID_LENGTH
        and _ID_RE.fullmatch(value) is not None
        and not _is_windows_device(value)
        and value not in _RESERVED_IDS
    )


def is_sha256(value: object) -> TypeGuard[str]:
    """Whether ``value`` is a lowercase hex SHA-256 digest, as manifests pin files."""
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


def is_semver(value: str) -> bool:
    """Whether ``value`` is a version a manifest could carry."""
    return _is_semver(value)


def _is_semver(value: str) -> bool:
    try:
        semver_key(value)
    except ManifestError:
        return False
    return True


def semver_key(version: str) -> Semver:
    """Sort key by SemVer precedence: ``1.0.0-alpha.2 < 1.0.0-alpha.10 < 1.0.0``."""
    if _SEMVER_RE.fullmatch(version) is None:
        raise ManifestError(f"{version!r} is not semver")
    try:
        return parse_semver(version)
    except ValueError as exc:
        raise ManifestError(str(exc)) from exc
