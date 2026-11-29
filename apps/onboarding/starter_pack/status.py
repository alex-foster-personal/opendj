"""What the starter pack button would install, and whether it already is.

Never raises for a network problem: an unreachable host is the ``offline``
state the card renders with a retry, and a 404 on the manifest is
``not_published``, which hides the card (no pack is out yet).

-Claude
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from apps.onboarding.starter_pack.config import load_config
from apps.onboarding.starter_pack.install import fetch_manifest, read_marker
from apps.onboarding.starter_pack.manifest import StarterPackError


def starter_pack_status(*, data_dir: Path | None, manifest_url: str) -> dict[str, Any]:
    config = load_config()
    answer: dict[str, Any] = {
        "manifest_url": manifest_url,
        "manifest_url_source": config.manifest_url_source if manifest_url == config.manifest_url else "argument",
        "state": "available",
        "error": None,
        "message": None,
        "pack": None,
        "installed": None,
    }
    try:
        manifest, _ = fetch_manifest(manifest_url)
    except StarterPackError as exc:
        state = exc.code if exc.code in {"offline", "not_published"} else "unavailable"
        answer.update(state=state, error=exc.code, message=str(exc))
        return answer
    answer["pack"] = {
        "id": manifest.id,
        "name": manifest.name,
        "version": manifest.version,
        "description": manifest.description,
        "total_bytes": manifest.total_bytes(),
        "tracks": [
            {
                "id": t.id,
                "title": t.title,
                "artist": t.artist,
                "licence": t.licence,
                "licence_url": t.licence_url,
                "source_url": t.source_url,
                "attribution": t.attribution,
            }
            for t in manifest.tracks
        ],
    }
    marker = read_marker(data_dir, manifest.id) if data_dir is not None else None
    if marker is not None:
        answer["state"] = "installed"
        answer["installed"] = {
            "playlist_id": marker["playlist_id"],
            "playlist_name": marker["playlist_name"],
            "tracks": marker["tracks"],
        }
    return answer


__all__ = ["starter_pack_status"]
