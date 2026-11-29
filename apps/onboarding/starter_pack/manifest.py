"""Starter pack manifest: schema, validation, hashing (ONBOARD-17120).

A pack is a directory: ``manifest.json``, ``ATTRIBUTION.txt``, ``audio/*`` and
``analysis/*.json``. Every file the installer fetches is listed with its size
and sha256, so a download is either byte-exact or refused.

Requirements (mini-PRD):
  ✔︎ ✅ 🎯 a manifest with an unknown schema, a missing licence or a path that
    escapes the pack is refused before anything downloads.
    [if] a track has no licence or attribution [then ⛔️] load_manifest raises
    [if] a file path contains '..' or is absolute [then ⛔️] load_manifest raises
    [if] schema is not opendj.starter-pack/1 [then ⛔️] load_manifest raises

-Claude
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any

SCHEMA: str = "opendj.starter-pack/1"
ANALYSIS_SCHEMA: str = "opendj.starter-pack.analysis/1"
MANIFEST_NAME: str = "manifest.json"
ATTRIBUTION_NAME: str = "ATTRIBUTION.txt"


class StarterPackError(Exception):
    """A refusal with a stable code an agent or the UI can branch on."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class PackFile:
    path: str  # pack-relative POSIX path, or an absolute https URL
    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class PackTrack:
    id: str
    title: str
    artist: str
    licence: str
    licence_url: str
    source_url: str
    attribution: str
    audio: PackFile
    analysis: PackFile


@dataclass(frozen=True, slots=True)
class PackManifest:
    schema: str
    id: str
    name: str
    version: str
    description: str
    attribution: PackFile
    tracks: tuple[PackTrack, ...]
    analysis_backends: tuple[str, ...]

    def files(self) -> list[PackFile]:
        return [self.attribution, *(f for t in self.tracks for f in (t.audio, t.analysis))]

    def total_bytes(self) -> int:
        return sum(f.size for f in self.files())

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["tracks"] = [asdict(t) for t in self.tracks]
        data["analysis_backends"] = list(self.analysis_backends)
        return data


# ----------------------------------------------------------------- helpers


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(data: Any) -> str:
    """Byte-stable JSON: what makes two builds of one pack diff clean."""
    return json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _text(item: dict[str, Any], name: str, label: str) -> str:
    value = item.get(name)
    if not isinstance(value, str) or not value.strip():
        raise StarterPackError("manifest_invalid", f"{label}: {name} must be a non-empty string")
    return value.strip()


def _safe_path(value: str, label: str) -> str:
    if value.startswith(("https://", "http://")):
        return value
    posix = PurePosixPath(value)
    if posix.is_absolute() or ".." in posix.parts or "\\" in value:
        raise StarterPackError("manifest_invalid", f"{label}: path {value!r} must stay inside the pack")
    return posix.as_posix()


def _file(raw: Any, label: str) -> PackFile:
    if not isinstance(raw, dict):
        raise StarterPackError("manifest_invalid", f"{label} must be an object")
    sha = _text(raw, "sha256", label).lower()
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise StarterPackError("manifest_invalid", f"{label}: sha256 must be 64 hex chars")
    size = raw.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise StarterPackError("manifest_invalid", f"{label}: size must be a non-negative integer")
    return PackFile(path=_safe_path(_text(raw, "path", label), label), sha256=sha, size=size)


def parse_manifest(raw: Any) -> PackManifest:
    if not isinstance(raw, dict):
        raise StarterPackError("manifest_invalid", "manifest root must be an object")
    if raw.get("schema") != SCHEMA:
        raise StarterPackError("manifest_invalid", f"unsupported schema {raw.get('schema')!r} (expected {SCHEMA})")
    tracks_raw = raw.get("tracks")
    if not isinstance(tracks_raw, list) or not tracks_raw:
        raise StarterPackError("manifest_invalid", "tracks must be a non-empty list")
    tracks: list[PackTrack] = []
    seen: set[str] = set()
    for index, item in enumerate(tracks_raw):
        label = f"tracks[{index}]"
        if not isinstance(item, dict):
            raise StarterPackError("manifest_invalid", f"{label} must be an object")
        track_id = _text(item, "id", label)
        if track_id in seen:
            raise StarterPackError("manifest_invalid", f"duplicate track id {track_id!r}")
        seen.add(track_id)
        tracks.append(
            PackTrack(
                id=track_id,
                title=_text(item, "title", label),
                artist=_text(item, "artist", label),
                licence=_text(item, "licence", label),
                licence_url=_text(item, "licence_url", label),
                source_url=_text(item, "source_url", label),
                attribution=_text(item, "attribution", label),
                audio=_file(item.get("audio"), f"{label}.audio"),
                analysis=_file(item.get("analysis"), f"{label}.analysis"),
            )
        )
    backends = raw.get("analysis_backends")
    if not isinstance(backends, list) or not all(isinstance(b, str) and b for b in backends):
        raise StarterPackError("manifest_invalid", "analysis_backends must be a list of backend names")
    return PackManifest(
        schema=SCHEMA,
        id=_text(raw, "id", "manifest"),
        name=_text(raw, "name", "manifest"),
        version=_text(raw, "version", "manifest"),
        description=_text(raw, "description", "manifest"),
        attribution=_file(raw.get("attribution"), "attribution"),
        tracks=tuple(tracks),
        analysis_backends=tuple(backends),
    )


def load_manifest_bytes(data: bytes) -> PackManifest:
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StarterPackError("manifest_invalid", f"manifest is not JSON: {exc}") from exc
    return parse_manifest(raw)


__all__ = [
    "ANALYSIS_SCHEMA",
    "ATTRIBUTION_NAME",
    "MANIFEST_NAME",
    "SCHEMA",
    "PackFile",
    "PackManifest",
    "PackTrack",
    "StarterPackError",
    "canonical_json",
    "load_manifest_bytes",
    "parse_manifest",
    "sha256_file",
]
