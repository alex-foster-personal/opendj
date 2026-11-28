"""Listing-column stem bundle summaries (manifest-only, not playback validation)."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterable
from copy import deepcopy
from pathlib import Path
from typing import Any

from apps.stems.artifact_types import StemArtifactError
from apps.stems.artifacts_models import DEFAULT_STEMS_DIR, validate_stable_id

_STEM_GROUPS: dict[str, tuple[str, ...]] = {
    "V": ("vocals",),
    "D": ("drums",),
    # Everything that is not vocals or drums, under either layout. RoFormer's
    # single `instrumental` part and Demucs's bass+other both land here, which
    # is what makes one column readable across two different splits.
    "I": ("bass", "other", "instrumental"),
}


# Cheap as one summary is, build_track_rows asks for one per row and the All
# Tracks pane re-walks every row every LIBRARY_FALLBACK_POLL_MS (60 s): on an
# 8k-track library that is 8k manifest reads plus up to 4 stats each, every
# minute, per open pane. Cache per (root, stable_id) with an explicit bound.
#
# A TTL rather than an mtime revalidation because the common answer is "none"
# -- a track with no bundle has no manifest to stat, so only a clock can bound
# how long that answer is trusted, and one freshness contract beats two.
# 30 s mirrors config.FILE_EXISTS_TTL_S and is half the library poll, so a
# bundle that lands (or is deleted) is on screen by the next poll at worst.
STEM_SUMMARY_TTL_S: float = 30.0
_STEM_SUMMARY_LOCK = threading.Lock()
_STEM_SUMMARY_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}


def summarize_stem_bundle(stable_id: str, *, stems_dir: Path = DEFAULT_STEMS_DIR) -> dict[str, Any]:
    """A cheap listing badge for one bundle, cached for STEM_SUMMARY_TTL_S.

    Each caller gets its own copy: summaries are handed to row serializers
    that must not be able to reach back into the cache.
    """
    key = (str(stems_dir), stable_id)
    now = time.monotonic()
    with _STEM_SUMMARY_LOCK:
        hit = _STEM_SUMMARY_CACHE.get(key)
    if hit is not None and now - hit[0] < STEM_SUMMARY_TTL_S:
        return deepcopy(hit[1])
    summary = _read_stem_summary(stable_id, stems_dir)
    with _STEM_SUMMARY_LOCK:
        _STEM_SUMMARY_CACHE[key] = (now, summary)
    return deepcopy(summary)


def _summary_files(raw: Any) -> dict[str, Any]:
    """Extract summary file declarations with the same object contract as the reader."""
    if not isinstance(raw, dict):
        raise TypeError("manifest.json must be an object")
    files = raw.get("files")
    if not isinstance(files, dict):
        raise TypeError("files must be an object")
    return files


def _read_stem_summary(stable_id: str, stems_dir: Path) -> dict[str, Any]:
    """Read one bundle off disk: ``{"status": "none"}`` or ready.

    Never raises for a bad bundle -- an unreadable or malformed manifest is
    reported as ``none``, the same as absent, because the listing's job is to
    say "there is nothing playable here", not to diagnose why.
    """
    try:
        validate_stable_id(stable_id)
    except StemArtifactError:
        return {"status": "none"}

    from apps.stems import artifacts as artifacts_facade

    for root in artifacts_facade.stem_roots(stems_dir):
        bundle_dir = Path(root) / stable_id
        manifest_path = bundle_dir / "manifest.json"
        if not manifest_path.is_file():
            continue
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            files = _summary_files(raw)
        except (OSError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            # "invalid" is NOT "none": a bundle whose manifest is corrupt is a
            # thing to go and fix, and the column says so rather than showing
            # the same blank as a track that was simply never separated.
            return {"status": "invalid", "error": f"{type(exc).__name__}: {exc}"}

        groups: dict[str, dict[str, Any]] = {}
        total = 0
        suffixes: set[str] = set()
        for label, candidates in _STEM_GROUPS.items():
            group_bytes = 0
            present: list[str] = []
            for part in candidates:
                name = files.get(part)
                if not isinstance(name, str):
                    continue
                path = bundle_dir / name
                try:
                    group_bytes += path.stat().st_size
                except OSError:
                    continue
                present.append(part)
                suffixes.add(path.suffix.lower().lstrip("."))
            # `parts` names WHICH stems back this group, so a 2-part RoFormer
            # "I" (instrumental) is distinguishable from a Demucs "I"
            # (bass+other) in the UI without guessing from the byte count.
            groups[label] = {"bytes": group_bytes, "parts": present}
            total += group_bytes

        if not any(group["parts"] for group in groups.values()):
            listed = ", ".join(sorted({n for n in files.values() if isinstance(n, str)}))
            return {
                "status": "invalid",
                "error": f"every stem file listed in manifest.json is missing: {listed}",
            }

        model = raw.get("model") if isinstance(raw.get("model"), dict) else {}
        preset = raw.get("preset") if isinstance(raw.get("preset"), dict) else {}
        return {
            "status": "ready",
            "model": model.get("name"),
            "preset": preset.get("tag"),
            "overlap": preset.get("overlap"),
            "shifts": preset.get("shifts"),
            "format": next(iter(sorted(suffixes)), ""),
            "groups": groups,
            "total_bytes": total,
        }
    return {"status": "none"}


def bulk_stem_summaries(stable_ids: Iterable[str], *, stems_dir: Path = DEFAULT_STEMS_DIR) -> dict[str, dict[str, Any]]:
    """``summarize_stem_bundle`` for a listing page, keyed by stable_id.

    Repeat pages and the 60 s library re-poll are served from that function's
    TTL cache, so a warm page touches the filesystem not at all.
    """
    return {sid: summarize_stem_bundle(sid, stems_dir=stems_dir) for sid in stable_ids}
