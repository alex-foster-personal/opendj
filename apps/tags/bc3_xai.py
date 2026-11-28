"""xAI Grok draft helper for the BC3 dirty-metadata pipeline."""

from __future__ import annotations

import json

from apps.shared import xai_json

DIRTY_METADATA_DRAFT_SYSTEM = (
    "You propose cleaned title and artist strings for a DJ library row with obviously dirty metadata. "
    "Return JSON only with keys title and artist (strings). Strip download-site junk, jammed artist-in-title, "
    "and watermark text. Preserve intentional styling (ALL CAPS, punctuation styling) and version phrases "
    "(Original Mix, Remix) unless they are clearly junk brackets. Do not invent featuring credits."
)

load_xai_config = xai_json.load_xai_config


def draft_dirty_metadata_json(
    *,
    title: str,
    artist: str,
    filename: str = "",
    config: xai_json.XaiConfig | None = None,
    urlopen: xai_json.UrlOpen | None = None,
) -> tuple[dict[str, str], str]:
    """One Grok call for a single BC3 dirty-metadata row (per-track fan-out)."""
    user = json.dumps({"title": title, "artist": artist, "filename": filename}, ensure_ascii=False)
    parsed, model = xai_json.chat_json(
        system=DIRTY_METADATA_DRAFT_SYSTEM,
        user=user,
        config=config,
        urlopen=urlopen,
    )
    for key in ("title", "artist"):
        value = parsed.get(key)
        if not isinstance(value, str):
            raise RuntimeError(f"xAI dirty-metadata draft missing string {key!r}")
    return {"title": parsed["title"].strip(), "artist": parsed["artist"].strip()}, model
