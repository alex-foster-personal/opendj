"""Load stem bundles, resolve paths, and validate container metadata."""

from __future__ import annotations

import json
import logging
import stat
from collections.abc import Sequence
from pathlib import Path, PureWindowsPath
from typing import Any, Literal

from pydantic import ValidationError

from apps.stems.artifact_types import StemArtifactError, WavMetadata
from apps.stems.artifacts_flac import _require_flac_magic, read_flac_metadata
from apps.stems.artifacts_models import (
    DEFAULT_STEMS_DIR,
    FRAME_MISMATCH_TOL_S,
    STEM_LAYOUTS,
    STEM_PARTS,
    StemBundle,
    StemBundleNotFoundError,
    StemManifest,
    StemPart,
    _MEDIA_TYPES,
    _STEM_SUFFIXES,
    stems_accept_v2,
    validate_stable_id,
)
from apps.stems.constants import STEM_MANIFEST_FILENAME
from apps.stems.mp3_metadata import (
    _looks_like_mp3,
    _read_mp3_probe,
    read_mp3_metadata,
)
from apps.stems.wav_metadata import read_wav_metadata

LOGGER = logging.getLogger("apps.stems.artifacts")


def load_stem_bundle(
    stable_id: str,
    *,
    stems_dir: Path = DEFAULT_STEMS_DIR,
    roots: Sequence[Path] | None = None,
) -> StemBundle:
    """Load one complete, aligned bundle from the first valid root that has it.

    Roots are tried in ``stem_roots`` order. An invalid bundle is logged and
    does not shadow a valid lower-precedence bundle. If no candidate validates,
    the raised error identifies every configured root and each failed candidate.
    """
    validate_stable_id(stable_id)
    if roots is not None:
        search_roots = tuple(Path(root) for root in roots)
    else:
        from apps.stems import artifacts as artifacts_facade

        search_roots = artifacts_facade.stem_roots(stems_dir)
    if not search_roots:
        raise StemArtifactError("at least one stem root is required")
    failures: list[tuple[Path, StemArtifactError]] = []
    for root in search_roots:
        candidate = root.resolve() / stable_id
        if candidate.is_dir() and not candidate.is_symlink():
            try:
                return _load_from_root(stable_id, root.resolve())
            except StemArtifactError as exc:
                failures.append((root, exc))
                LOGGER.warning(
                    "invalid stem bundle skipped for fallback: stable_id=%s root=%s error=%s",
                    stable_id,
                    root,
                    exc,
                )
    roots_message = ", ".join(str(root) for root in search_roots)
    if failures:
        failures_message = "; ".join(f"{root}: {exc}" for root, exc in failures)
        raise StemArtifactError(
            f"no valid stem bundle exists for {stable_id!r} in any of "
            f"{roots_message}; failed candidates: {failures_message}"
        )
    raise StemBundleNotFoundError(f"no stem bundle exists for {stable_id!r} in any of {roots_message}")


def _load_from_root(stable_id: str, root: Path) -> StemBundle:
    bundle_dir = root / stable_id
    if not bundle_dir.is_dir() or bundle_dir.is_symlink():
        raise StemBundleNotFoundError(f"no stem bundle exists for {stable_id!r}")
    resolved_bundle = bundle_dir.resolve()
    try:
        resolved_bundle.relative_to(root)
    except ValueError as exc:
        raise StemArtifactError("stem bundle resolves outside the configured stems directory") from exc

    manifest_path = bundle_dir / "manifest.json"
    _require_regular_file(manifest_path, label="manifest.json")
    raw = read_manifest_raw(manifest_path)
    schema = raw.get("schema_version")
    if schema == 2:
        if not stems_accept_v2():
            raise StemArtifactError("manifest.json is stem schema v2 (farm FLAC); set MDT_STEMS_ACCEPT_V2=1 to play")
        return _load_v2_bundle(stable_id, resolved_bundle, raw)
    if schema == 3:
        return _load_v3_bundle(stable_id, resolved_bundle, raw)
    if schema != 1:
        raise StemArtifactError(f"unsupported stem schema_version {schema!r}")
    return _load_v1_bundle(stable_id, resolved_bundle, raw)


def read_manifest_raw(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StemArtifactError(f"manifest.json is unreadable JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise StemArtifactError("manifest.json must be a JSON object")
    return raw


def _load_v1_bundle(stable_id: str, bundle_dir: Path, raw: dict) -> StemBundle:
    try:
        manifest = StemManifest.model_validate(raw)
    except ValidationError as exc:
        raise StemArtifactError(f"manifest.json violates stem schema v1: {exc}") from exc
    if manifest.stable_id != stable_id:
        raise StemArtifactError(f"manifest stable_id {manifest.stable_id!r} does not match requested {stable_id!r}")

    files: dict[StemPart, Path] = {}
    metadata: dict[StemPart, WavMetadata] = {}
    containers: dict[StemPart, str] = {}
    for part in STEM_LAYOUTS[manifest.layout]:
        file_path = _resolve_stem_file(bundle_dir, manifest.files[part], part)
        files[part] = file_path
        part_meta, container = read_stem_container_metadata(file_path)
        metadata[part] = part_meta
        containers[part] = container

    unique_containers = set(containers.values())
    if len(unique_containers) != 1:
        raise StemArtifactError(
            "v1 bundle mixes containers "
            f"{ {part: containers[part] for part in containers} }; "
            "every part must share one codec"
        )
    container = unique_containers.pop()
    media_type = _MEDIA_TYPES[container]

    parts = STEM_LAYOUTS[manifest.layout]
    reference = metadata[parts[0]]
    for part in parts[1:]:
        _validate_v1_part_metadata(
            reference,
            metadata[part],
            reference_part=parts[0],
            part=part,
            container=container,
        )
    min_frames = min(metadata[part].frame_count for part in parts)
    alignment = WavMetadata(
        sample_rate=reference.sample_rate,
        frame_count=min_frames,
        channels=reference.channels,
    )
    return StemBundle(
        manifest=manifest,
        files=files,
        alignment=alignment,
        media_type=media_type,
        layout=manifest.layout,
    )


def _load_v2_bundle(stable_id: str, bundle_dir: Path, raw: dict) -> StemBundle:
    """Farm schema v2: FLAC parts + nested model/audio; project into v1 client shape."""
    if raw.get("stable_id") != stable_id:
        raise StemArtifactError(f"manifest stable_id {raw.get('stable_id')!r} does not match requested {stable_id!r}")
    model_obj = raw.get("model")
    if not isinstance(model_obj, dict) or not isinstance(model_obj.get("name"), str):
        raise StemArtifactError("v2 manifest model.name must be a string")
    model_name = model_obj["name"].strip()
    model_version = str(model_obj.get("version") or "unknown").strip() or "unknown"
    source = raw.get("source")
    if not isinstance(source, dict):
        raise StemArtifactError("v2 manifest source must be an object")
    files_raw = raw.get("files")
    if not isinstance(files_raw, dict) or set(files_raw) != set(STEM_PARTS):
        raise StemArtifactError(f"v2 files must contain exactly {STEM_PARTS!r}")
    audio = raw.get("audio")
    if not isinstance(audio, dict):
        raise StemArtifactError("v2 manifest audio must be an object")
    try:
        alignment = WavMetadata(
            sample_rate=int(audio["sample_rate"]),
            frame_count=int(audio["frame_count"]),
            channels=int(audio["channels"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise StemArtifactError(f"v2 manifest audio metadata incomplete: {exc}") from exc
    if alignment.sample_rate <= 0 or alignment.frame_count <= 0 or alignment.channels <= 0:
        raise StemArtifactError("v2 manifest audio metadata must be positive")

    files: dict[StemPart, Path] = {}
    for part in STEM_PARTS:
        declared = files_raw[part]
        if not isinstance(declared, str):
            raise StemArtifactError(f"v2 files.{part} must be a string path")
        file_path = _resolve_stem_file(bundle_dir, declared, part)
        _require_flac_magic(file_path)
        files[part] = file_path

    # Project into the existing StemManifest type for API callers.
    try:
        manifest = StemManifest.model_validate(
            {
                "schema_version": 1,
                "stable_id": stable_id,
                "model": {"name": model_name, "version": model_version},
                "source": {
                    "path": str(source.get("path") or "unknown"),
                    "sha256": str(source.get("sha256") or ("0" * 64)),
                },
                "files": {part: Path(files[part].name).name for part in STEM_PARTS},
            }
        )
    except ValidationError as exc:
        raise StemArtifactError(f"v2 manifest could not project to client contract: {exc}") from exc
    return StemBundle(manifest=manifest, files=files, alignment=alignment, media_type="audio/flac")


def _load_v3_bundle(stable_id: str, bundle_dir: Path, raw: dict) -> StemBundle:
    """Schema v3: an explicit ``layout`` and a matching part set, any codec.

    v1 and v2 both hard-code the Demucs four. v3 exists so a bundle can DECLARE
    which split it is, which is the whole point for RoFormer: two parts, one of
    them named ``instrumental``, and no drums signal in the box at all.

    Alignment comes from the manifest's ``audio`` block rather than being read
    out of the files, because MP3 has no cheap frame-exact header count. The
    generator is what measures it (ffprobe), so a wrong number here is a
    generator bug and shows up as a decode mismatch in the deck, not as a
    silently misaligned mix.
    """
    if raw.get("stable_id") != stable_id:
        raise StemArtifactError(f"manifest stable_id {raw.get('stable_id')!r} does not match requested {stable_id!r}")
    layout = raw.get("layout")
    if layout not in STEM_LAYOUTS:
        raise StemArtifactError(f"v3 manifest layout must be one of {sorted(STEM_LAYOUTS)}; got {layout!r}")
    parts = STEM_LAYOUTS[layout]

    model_obj = raw.get("model")
    if not isinstance(model_obj, dict) or not isinstance(model_obj.get("name"), str):
        raise StemArtifactError("v3 manifest model.name must be a string")
    source = raw.get("source")
    if not isinstance(source, dict):
        raise StemArtifactError("v3 manifest source must be an object")
    files_raw = raw.get("files")
    if not isinstance(files_raw, dict) or set(files_raw) != set(parts):
        raise StemArtifactError(f"v3 files must contain exactly {parts!r} for {layout}")

    audio = raw.get("audio")
    if not isinstance(audio, dict):
        raise StemArtifactError("v3 manifest audio must be an object")
    try:
        alignment = WavMetadata(
            sample_rate=int(audio["sample_rate"]),
            frame_count=int(audio["frame_count"]),
            channels=int(audio["channels"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise StemArtifactError(f"v3 manifest audio metadata incomplete: {exc}") from exc
    if alignment.sample_rate <= 0 or alignment.frame_count <= 0 or alignment.channels <= 0:
        raise StemArtifactError("v3 manifest audio metadata must be positive")

    files, media_types = _resolve_v3_files(bundle_dir, files_raw, parts)

    try:
        manifest = StemManifest.model_validate(
            {
                "schema_version": 1,
                "stable_id": stable_id,
                "layout": layout,
                "model": {
                    "name": model_obj["name"].strip(),
                    "version": str(model_obj.get("version") or "unknown").strip() or "unknown",
                },
                "source": {
                    "path": str(source.get("path") or "unknown"),
                    "sha256": str(source.get("sha256") or ("0" * 64)),
                },
                "files": {part: files[part].name for part in parts},  # type: ignore[index]
            }
        )
    except ValidationError as exc:
        raise StemArtifactError(f"v3 manifest could not project to client contract: {exc}") from exc
    return StemBundle(
        manifest=manifest,
        files=files,
        alignment=alignment,
        media_type=media_types.pop(),
        layout=layout,
    )


def _resolve_v3_files(
    bundle_dir: Path, files_raw: dict[Any, Any], parts: tuple[str, ...]
) -> tuple[dict[StemPart, Path], set[str]]:
    """Resolve v3 parts and require one codec across the declared layout."""
    files: dict[StemPart, Path] = {}
    media_types: set[str] = set()
    for part in parts:
        declared = files_raw[part]
        if not isinstance(declared, str):
            raise StemArtifactError(f"v3 files.{part} must be a string path")
        file_path = _resolve_stem_file(bundle_dir, declared, part)
        files[part] = file_path  # type: ignore[index]
        media_types.add(_MEDIA_TYPES[file_path.suffix.lower()])
    if len(media_types) != 1:
        raise StemArtifactError(f"v3 bundle mixes codecs {sorted(media_types)}; every part must share one")
    return files, media_types


_LAYOUT_PART_STEM_NAMES: frozenset[str] = frozenset(part for parts in STEM_LAYOUTS.values() for part in parts)

StemArtifactDisposition = Literal["required", "stale"]


def classify_bundle_top_level_artifact(
    bundle_dir: Path,
    artifact_name: str,
    *,
    manifest: StemManifest,
) -> StemArtifactDisposition:
    """Classify one top-level bundle entry for cleanup planning (read-only; never deletes).

    Separates required manifest inputs and carry-over sidecars from stale regenerable
    stem-part files left after codec swaps. Planners use this name/manifest logic only;
    this module still never deletes or repairs audio.
    """
    _ = bundle_dir
    declared_basenames = set(manifest.files.values())
    if artifact_name == STEM_MANIFEST_FILENAME:
        return "required"
    if artifact_name in declared_basenames:
        return "required"
    if Path(artifact_name).stem in _LAYOUT_PART_STEM_NAMES:
        return "stale"
    return "required"


def resolve_manifest_stem_path(bundle_dir: Path, declared_name: str, part: StemPart) -> Path:
    """Resolve a manifest-declared stem path within its bundle root."""
    return _resolve_stem_file(bundle_dir, declared_name, part)


def _resolve_stem_file(bundle_dir: Path, declared_name: str, part: StemPart) -> Path:
    declared_path = Path(declared_name)
    suffix = declared_path.suffix.lower()
    if (
        declared_path.is_absolute()
        or PureWindowsPath(declared_name).is_absolute()
        or ".." in declared_path.parts
        or suffix not in _STEM_SUFFIXES
    ):
        raise StemArtifactError(f"{part} file entry must be a relative .wav/.flac/.mp3 path within its bundle")
    candidate = bundle_dir / declared_path
    _require_regular_file(candidate, label=f"{part} stem")
    resolved = candidate.resolve()
    try:
        resolved.relative_to(bundle_dir)
    except ValueError as exc:
        raise StemArtifactError(f"{part} stem resolves outside its bundle") from exc
    return resolved


def _require_regular_file(path: Path, *, label: str) -> None:
    try:
        mode = path.lstat().st_mode
    except OSError as exc:
        raise StemArtifactError(f"{label} is missing or unreadable") from exc
    if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
        raise StemArtifactError(f"{label} must be a real regular file, not a symlink or directory")


# ---------------------------------------------------------------------------
# Container metadata validation (v1 parts: WAV, FLAC, MP3)
# ---------------------------------------------------------------------------


def read_stem_container_metadata(path: Path) -> tuple[WavMetadata, str]:
    """Read one stem part's geometry from its declared suffix and magic bytes."""
    suffix = path.suffix.lower()
    if suffix not in _STEM_SUFFIXES:
        raise StemArtifactError(f"{path.name} must use a supported stem suffix {sorted(_STEM_SUFFIXES)}")
    try:
        with path.open("rb") as source:
            magic = source.read(12)
    except OSError as exc:
        raise StemArtifactError(f"cannot read container header for {path.name}: {exc}") from exc

    if suffix == ".wav":
        if len(magic) < 12 or magic[:4] != b"RIFF" or magic[8:12] != b"WAVE":
            raise StemArtifactError(f"{path.name} suffix is .wav but content is not RIFF/WAVE")
        return read_wav_metadata(path), ".wav"
    if suffix == ".flac":
        if len(magic) < 4 or magic[:4] != b"fLaC":
            raise StemArtifactError(f"{path.name} suffix is .flac but content is not FLAC")
        return read_flac_metadata(path), ".flac"
    if suffix == ".mp3":
        probe = _read_mp3_probe(path, magic)
        if not _looks_like_mp3(probe):
            raise StemArtifactError(f"{path.name} suffix is .mp3 but content is not MPEG audio")
        return read_mp3_metadata(path), ".mp3"
    raise StemArtifactError(f"{path.name} uses unsupported container {suffix!r}")


def _validate_v1_part_metadata(
    reference: WavMetadata,
    candidate: WavMetadata,
    *,
    reference_part: str,
    part: str,
    container: str,
) -> None:
    """Require one part's geometry to match the fixed reference part."""
    if candidate.sample_rate != reference.sample_rate:
        raise StemArtifactError(
            f"{part} sample_rate {candidate.sample_rate} does not match "
            f"{reference_part} sample_rate {reference.sample_rate}"
        )
    if candidate.channels != reference.channels:
        raise StemArtifactError(
            f"{part} channels {candidate.channels} does not match {reference_part} channels {reference.channels}"
        )
    if container in {".wav", ".flac"}:
        if candidate.frame_count != reference.frame_count:
            raise StemArtifactError(
                f"{part} metadata {candidate!r} does not align with {reference_part} metadata {reference!r}"
            )
        return
    frame_gap = abs(candidate.frame_count - reference.frame_count)
    if frame_gap > FRAME_MISMATCH_TOL_S * reference.sample_rate:
        raise StemArtifactError(
            f"{part} frame_count {candidate.frame_count} differs from "
            f"{reference_part} frame_count {reference.frame_count} by {frame_gap} "
            f"frames (> {FRAME_MISMATCH_TOL_S}s at {reference.sample_rate} Hz)"
        )
