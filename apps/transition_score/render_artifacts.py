"""Private, typed provenance for kept try-er renders.

The files in a kept render directory are an internal cache of the exact inputs used
to make its audio.  This module deliberately does not read paths from the compiled
document: lane drawing opens only the fixed files in the validated render folder.
"""

from __future__ import annotations

import hashlib
import json
import math
import string
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from apps.autodj.contract import RenderLayout, TrackProfile

RENDER_BATCH_JSON = "render-batch.json"
KEPT_RENDER_PLAN = "plan.json"
ARTIFACT_VERSION = 1
_PROFILE_ADAPTER = TypeAdapter(TrackProfile)


class RenderArtifactError(ValueError):
    """A kept render's provenance or compiled document cannot be trusted."""


@dataclass(frozen=True)
class RenderArtifact:
    candidate_id: str
    document: dict[str, Any]
    out_profile: TrackProfile
    in_profile: TrackProfile
    out_deck: int
    in_deck: int
    layout: RenderLayout
    shared_start_out_bar: float
    plan_sha256: str


def profile_json(profile: TrackProfile) -> dict[str, Any]:
    """Serialize the complete typed profile, including fields omitted by ``summary``."""
    return _PROFILE_ADAPTER.dump_python(profile, mode="json")


def _finite(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise RenderArtifactError(f"render-batch.json has no finite {name}")
    return float(value)


def _layout(value: object, candidate_id: str) -> RenderLayout:
    if not isinstance(value, dict):
        raise RenderArtifactError(f"render-batch.json has an invalid layout for candidate {candidate_id!r}")
    try:
        layout = RenderLayout(**value)
    except (TypeError, ValueError) as error:
        raise RenderArtifactError(f"render-batch.json has an invalid layout for candidate {candidate_id!r}") from error
    for name in ("start_out_bar", "start_out_s", "in_ratio", "in_fold", "end_in_bar", "out_bar_s", "out_ratio"):
        _finite(getattr(layout, name), f"layout {name} for candidate {candidate_id!r}")
    if layout.in_ratio <= 0 or layout.out_ratio <= 0 or layout.out_bar_s <= 0:
        raise RenderArtifactError(f"render-batch.json has a non-positive layout for candidate {candidate_id!r}")
    return layout


def _safe_file(root: Path, relative: str, candidate_id: str | None = None) -> Path:
    base = root.resolve()
    path = root / relative
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        label = f" for candidate {candidate_id!r}" if candidate_id is not None else ""
        raise RenderArtifactError(f"{relative}{label} is unreadable") from error
    if not resolved.is_relative_to(base) or not resolved.is_file():
        label = f" for candidate {candidate_id!r}" if candidate_id is not None else ""
        raise RenderArtifactError(f"{relative}{label} is outside the kept render")
    return resolved


def _candidate_root(job_dir: Path, candidate_id: str) -> Path:
    job_root = job_dir.resolve()
    candidate_root = job_dir / candidate_id
    try:
        resolved = candidate_root.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise RenderArtifactError(f"candidate {candidate_id!r} render is unreadable") from error
    if not resolved.is_relative_to(job_root) or not resolved.is_dir():
        raise RenderArtifactError(f"candidate {candidate_id!r} render is outside the kept render")
    return resolved


def _json_file(root: Path, relative: str, candidate_id: str | None = None) -> dict[str, Any]:
    path = _safe_file(root, relative, candidate_id)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        label = f" for candidate {candidate_id!r}" if candidate_id is not None else ""
        raise RenderArtifactError(f"{relative}{label} is not valid JSON") from error
    if not isinstance(value, dict):
        label = f" for candidate {candidate_id!r}" if candidate_id is not None else ""
        raise RenderArtifactError(f"{relative}{label} is not a JSON object")
    return value


def _document_shape(document: dict[str, Any], candidate_id: str) -> None:
    events = document.get("events")
    if not isinstance(events, list):
        raise RenderArtifactError(f"plan.json for candidate {candidate_id!r} has no event list")
    for event in events:
        if not isinstance(event, dict) or not isinstance(event.get("at"), dict):
            raise RenderArtifactError(f"plan.json for candidate {candidate_id!r} has an invalid event")
        body = event.get("cmd", event.get("ramp"))
        if not isinstance(body, dict) or not isinstance(body.get("type"), str):
            raise RenderArtifactError(f"plan.json for candidate {candidate_id!r} has an invalid event")


def write_render_batch(
    job_dir: Path,
    *,
    shared_start_out_bar: float,
    out_profile: TrackProfile,
    in_profile: TrackProfile,
    candidates: Mapping[str, Mapping[str, Any]],
) -> None:
    """Write complete render provenance without replacing an existing batch."""
    start = _finite(shared_start_out_bar, "shared_start_out_bar")
    metadata = {
        "version": ARTIFACT_VERSION,
        "shared_start_out_bar": start,
        "profiles": {
            out_profile.stable_id: profile_json(out_profile),
            in_profile.stable_id: profile_json(in_profile),
        },
        "candidates": {candidate_id: dict(entry) for candidate_id, entry in candidates.items()},
    }
    job_dir.mkdir(parents=True, exist_ok=True)
    try:
        with (job_dir / RENDER_BATCH_JSON).open("x", encoding="utf-8", newline="\n") as handle:
            json.dump(metadata, handle, sort_keys=True, separators=(",", ":"))
    except OSError as error:
        raise RenderArtifactError(f"{RENDER_BATCH_JSON} could not be written") from error


def _metadata_inputs(
    metadata: dict[str, Any], candidate_id: str, out_id: str, in_id: str
) -> tuple[float, TrackProfile, TrackProfile, dict[str, Any]]:
    if metadata.get("version") != ARTIFACT_VERSION:
        raise RenderArtifactError(f"{RENDER_BATCH_JSON} has an unsupported version")
    shared_start = _finite(metadata.get("shared_start_out_bar"), "shared_start_out_bar")
    profiles = metadata.get("profiles")
    candidates = metadata.get("candidates")
    if not isinstance(profiles, dict) or not isinstance(candidates, dict):
        raise RenderArtifactError(f"{RENDER_BATCH_JSON} is incomplete")
    entry = candidates.get(candidate_id)
    if not isinstance(entry, dict):
        raise RenderArtifactError(f"{RENDER_BATCH_JSON} is missing candidate {candidate_id!r}")
    try:
        out_profile = _PROFILE_ADAPTER.validate_python(profiles[out_id])
        in_profile = _PROFILE_ADAPTER.validate_python(profiles[in_id])
    except (KeyError, ValidationError, TypeError) as error:
        raise RenderArtifactError(
            f"{RENDER_BATCH_JSON} has unusable profiles for candidate {candidate_id!r}"
        ) from error
    if out_profile.stable_id != out_id or in_profile.stable_id != in_id:
        raise RenderArtifactError(f"{RENDER_BATCH_JSON} profiles do not match candidate {candidate_id!r}")
    return shared_start, out_profile, in_profile, entry


def _metadata_roles(entry: dict[str, Any], candidate_id: str) -> tuple[int, int, RenderLayout]:
    try:
        out_deck = entry["out_deck"]
        in_deck = entry["in_deck"]
    except KeyError as error:
        raise RenderArtifactError(f"{RENDER_BATCH_JSON} has incomplete candidate {candidate_id!r}") from error
    if (
        isinstance(out_deck, bool)
        or isinstance(in_deck, bool)
        or not isinstance(out_deck, int)
        or not isinstance(in_deck, int)
        or out_deck == in_deck
        or out_deck <= 0
        or in_deck <= 0
    ):
        raise RenderArtifactError(f"{RENDER_BATCH_JSON} has invalid deck roles for candidate {candidate_id!r}")
    layout = _layout(entry.get("layout"), candidate_id)
    return out_deck, in_deck, layout


def _validated_plan(job_dir: Path, candidate_id: str, out_deck: int, in_deck: int, digest: object) -> dict[str, Any]:
    if (
        not isinstance(digest, str)
        or len(digest) != hashlib.sha256().digest_size * 2
        or any(character not in string.hexdigits for character in digest)
    ):
        raise RenderArtifactError(f"render-batch.json has no plan digest for candidate {candidate_id!r}")
    candidate_root = _candidate_root(job_dir, candidate_id)
    _safe_file(candidate_root, f"decks/deck{out_deck}.wav", candidate_id)
    _safe_file(candidate_root, f"decks/deck{in_deck}.wav", candidate_id)
    if not (candidate_root / KEPT_RENDER_PLAN).exists():
        raise RenderArtifactError(
            f"plan.json for candidate {candidate_id!r} is missing: render the pair again for lanes"
        )
    plan_path = _safe_file(candidate_root, KEPT_RENDER_PLAN, candidate_id)
    try:
        actual = hashlib.sha256(plan_path.read_bytes()).hexdigest()
    except OSError as error:
        raise RenderArtifactError(f"plan.json for candidate {candidate_id!r} is unreadable") from error
    if actual != digest:
        raise RenderArtifactError(f"plan.json for candidate {candidate_id!r} does not match render-batch.json")
    document = _json_file(candidate_root, KEPT_RENDER_PLAN, candidate_id)
    _document_shape(document, candidate_id)
    return document


def load_render_artifact(job_dir: Path, candidate_id: str, out_id: str, in_id: str) -> RenderArtifact:
    """Load and validate one candidate's fixed kept artifacts."""
    if not (job_dir / RENDER_BATCH_JSON).exists():
        raise RenderArtifactError(f"job has no {RENDER_BATCH_JSON}: render the pair again for lanes")
    metadata = _json_file(job_dir, RENDER_BATCH_JSON)
    shared_start, out_profile, in_profile, entry = _metadata_inputs(metadata, candidate_id, out_id, in_id)
    out_deck, in_deck, layout = _metadata_roles(entry, candidate_id)
    if not math.isclose(layout.start_out_bar, shared_start, rel_tol=0.0, abs_tol=1e-9):
        raise RenderArtifactError(
            f"render-batch.json layout disagrees with the shared start for candidate {candidate_id!r}"
        )
    digest = entry.get("plan_sha256")
    document = _validated_plan(job_dir, candidate_id, out_deck, in_deck, digest)
    return RenderArtifact(
        candidate_id,
        document,
        out_profile,
        in_profile,
        out_deck,
        in_deck,
        layout,
        shared_start,
        digest,
    )
