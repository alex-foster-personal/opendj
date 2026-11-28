"""Flag file location and JSON override I/O.

``<data-dir>/feature-flags.json`` is the default on-disk override surface; env
vars and shipped profiles can redirect resolution (see :func:`flags_path`).
Reading is strict: unknown keys and non-boolean values raise :class:`FlagFileError`
rather than being interpreted.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from apps.feature_flags.profiles import DEFAULT_PROFILE, profile_path, selected_profile
from apps.shared.atomic_text import write_atomic

#: Where the file lives inside the data dir, unless the env var overrides it.
FLAGS_FILENAME: str = "feature-flags.json"

FLAGS_FILE_ENV: str = "MDT_FEATURE_FLAGS_FILE"


class FlagFileError(RuntimeError):
    """The flag file exists but this process will not guess what it meant."""


class FlagWriteRefused(RuntimeError):
    """An override write was refused: unknown id, non-boolean, or a shipped profile is the source."""


#: Flags are read once at engine start (FLAG-02), so a write never changes the running process.
APPLIES_NEXT_START: str = "next_start"


def flags_path(data_dir: Path | str) -> Path:
    """Where flags are read from, most specific source first.

    1. ``MDT_FEATURE_FLAGS_FILE``  an explicit path, for a lane or a test
    2. ``MDT_BUILD_PROFILE``      a named profile shipped in-repo
    3. ``<data-dir>/feature-flags.json``  the user's own overrides

    2 beats 3 on purpose: a packaged store build must not be re-enabled by a
    file dropped into the data dir. See apps/feature_flags/profiles.py.
    """
    override = os.environ.get(FLAGS_FILE_ENV, "").strip()
    if override:
        return Path(override)
    profile = profile_path(selected_profile())
    if profile is not None:
        return profile
    return Path(data_dir) / FLAGS_FILENAME


def read_overrides(path: Path, declared: frozenset[str]) -> dict[str, bool]:
    """Parse the file, refusing anything ambiguous."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise FlagFileError(
            f"{path} is not valid JSON ({exc}). RUNBOOK: fix or delete it. It "
            "is not treated as absent -- a broken flag file must not silently "
            "become 'every flag at its default'."
        ) from exc
    if not isinstance(raw, dict):
        raise FlagFileError(f'{path} must hold a JSON object of {{"flag_id": true|false}}, found {type(raw).__name__}')
    overrides: dict[str, bool] = {}
    for key, value in raw.items():
        if key not in declared:
            raise FlagFileError(
                f"{path} sets unknown flag {key!r}. Declared flags: "
                f"{sorted(declared) or ['<none declared>']}. Add a FlagDef to "
                "apps/feature_flags/store.FLAGS, or remove the key -- an "
                "override nothing reads is a lie about what is switched on."
            )
        if not isinstance(value, bool):
            raise FlagFileError(
                f"{path} sets {key!r} to {value!r}; a flag is true or false, "
                "and this reader will not decide whether a string or a number "
                "meant on or off."
            )
        overrides[key] = value
    return overrides


def write_override(path: Path, declared: frozenset[str], flag_id: str, value: object) -> dict[str, object]:
    """Set (``True``/``False``) or remove (``None``) ONE override in the flag file at ``path``.

    Validation is the reader's: the merged document is re-parsed by
    :func:`read_overrides` before it is written, so the writer cannot store
    anything the next start would refuse. Refused when a named build profile
    (the App Store one included) is the resolved source: a shipped profile is
    the build's contract, not a per-machine setting. Atomic (temp + rename).
    """
    profile = selected_profile()
    if profile != DEFAULT_PROFILE and Path(path) == profile_path(profile):
        raise FlagWriteRefused(
            f"build profile {profile!r} supplies this process's flags ({path}); a shipped profile "
            "cannot be overridden per machine, so a store build stays the store build"
        )
    if flag_id not in declared:
        raise FlagWriteRefused(f"unknown flag {flag_id!r}. Declared flags: {sorted(declared) or ['<none declared>']}")
    if value is not None and not isinstance(value, bool):
        raise FlagWriteRefused(f"{flag_id!r} value must be true, false or null (back to default), got {value!r}")
    current = read_overrides(path, declared) if path.is_file() else {}
    if value is None:
        current.pop(flag_id, None)
    else:
        current[flag_id] = value
    write_atomic(path, json.dumps(current, indent=2, sort_keys=True) + "\n")
    stored = read_overrides(path, declared)
    return {"flag_id": flag_id, "override": stored.get(flag_id), "path": str(path), "applies": APPLIES_NEXT_START}


__all__ = [
    "APPLIES_NEXT_START",
    "FLAGS_FILENAME",
    "FLAGS_FILE_ENV",
    "FlagFileError",
    "FlagWriteRefused",
    "flags_path",
    "read_overrides",
    "write_override",
]
