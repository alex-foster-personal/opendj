"""Public contract for SoundCloud (SC-16793, private-path-redacted).

Code outside ``apps.soundcloud`` imports only this module; delivery layers may also
use ``apps.soundcloud.http``. Standard library and pydantic only.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CONTRACT_VERSION = "soundcloud/1"

#: Where the maintainer registers the API app (needs SoundCloud Artist Pro, self-serve since Mon 18 May 2026).
APP_REGISTRATION_URL = "https://soundcloud.com/you/apps"

Sharing = Literal["public", "private"]
UploadState = Literal["queued", "joining", "uploading", "succeeded", "failed"]

#: What an upload must acknowledge before any audio leaves the machine.
UPLOAD_RIGHTS_REMINDER = (
    "You must own the rights to every recording you publish on SoundCloud, or have a "
    "license that allows it. Open DJ does not grant those rights. SoundCloud may block "
    "or take down a mix that its content checks match."
)


class SoundcloudStatus(BaseModel):
    """Is the API path usable: app credentials present, signed in, as whom."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    configured: bool
    missing: tuple[str, ...]
    signed_in: bool
    username: str | None = None
    permalink_url: str | None = None
    redirect_uri: str | None = None
    registration_url: str = APP_REGISTRATION_URL


class SoundcloudTrackRow(BaseModel):
    """One of the user's own tracks, as the SoundCloud tab and OJ list it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    title: str
    permalink_url: str
    playback_count: int | None = None
    favoritings_count: int | None = None
    comment_count: int | None = None
    duration_ms: int | None = None
    created_at: str | None = None
    artwork_url: str | None = None
    sharing: str | None = None


class SoundcloudTracksOut(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source: Literal["api", "browser"]
    tracks: tuple[SoundcloudTrackRow, ...]
    next_href: str | None = None


class SoundcloudUploadIn(BaseModel):
    """One recorded set to publish. ``acknowledge_rights`` must be true."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    session_id: str = Field(min_length=1)
    acknowledge_rights: bool
    title: str | None = Field(default=None, max_length=200)
    description_intro: str | None = Field(default=None, max_length=2000)
    tags: tuple[str, ...] = Field(default=(), max_length=30)
    genre: str | None = Field(default=None, max_length=100)
    sharing: Sharing = "private"
    artwork_path: str | None = None


class SoundcloudUploadOut(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    upload_id: str
    session_id: str
    state: UploadState
    bytes_total: int | None = None
    bytes_sent: int = 0
    title: str
    track_id: str | None = None
    permalink_url: str | None = None
    error: str | None = None


__all__ = [
    "APP_REGISTRATION_URL",
    "CONTRACT_VERSION",
    "UPLOAD_RIGHTS_REMINDER",
    "Sharing",
    "SoundcloudStatus",
    "SoundcloudTrackRow",
    "SoundcloudTracksOut",
    "SoundcloudUploadIn",
    "SoundcloudUploadOut",
    "UploadState",
]
