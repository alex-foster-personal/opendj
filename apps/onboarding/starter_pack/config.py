"""Starter pack configuration (ONBOARD-17120).

The manifest URL is the one value a release changes when a new pack ships, so
it lives here and nowhere else. ``OPENDJ_STARTER_PACK_MANIFEST_URL`` overrides
it for a local test server or a preview pack; the override is named in the
status answer so an agent can see which pack it is about to install.

-Claude
"""

from __future__ import annotations

import os
from dataclasses import dataclass

MANIFEST_URL_ENV: str = "OPENDJ_STARTER_PACK_MANIFEST_URL"
#: Pages serves the manifest; the audio and analysis files it names may sit on
#: R2 (absolute URLs) or beside it (relative paths). See the ADR.
DEFAULT_MANIFEST_URL: str = "https://open-dj.com/starter-packs/latest/manifest.json"
#: Where installed packs live, relative to the engine data dir.
PACKS_DIRNAME: str = "starter-packs"
HTTP_TIMEOUT_S: float = 30.0
CHUNK_BYTES: int = 1 << 16
PLAYLIST_VENDOR: str = "local"


@dataclass(frozen=True, slots=True)
class StarterPackConfig:
    manifest_url: str
    manifest_url_source: str  # "default" | "env"


def load_config() -> StarterPackConfig:
    override = os.environ.get(MANIFEST_URL_ENV, "").strip()
    if override:
        return StarterPackConfig(manifest_url=override, manifest_url_source="env")
    return StarterPackConfig(manifest_url=DEFAULT_MANIFEST_URL, manifest_url_source="default")
