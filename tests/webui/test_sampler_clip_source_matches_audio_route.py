"""The sampler clip source must be the file the deck's audio route plays.

Found Mon 16 Nov on silver: track 65af7144... has a stored file_path that is absent, yet
GET /api/v1/tracks/<id>/audio answers 200 from a copy that exists (rb_vendor.resolve_playable_audio
picks among track_locations). The sampler clip routes resolve through
``ProductionSources.audio_path`` -> ``apps.stems.cli.resolve_audio_path``, the stored path only, so
classic (``sampler_classic_clips.classic_source``) and edge (``sampler_clips.rendered_clip``)
clips of a track the decks play answer 404 AUDIO_NOT_FOUND.
The clip source now goes through the audio route's resolver.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from apps.shared.state.locations import PickedAudio
from apps.webui.server import rb_vendor, sampler_clips


@pytest.mark.requirement("EDGESAMP-15170")
def test_clip_source_resolves_the_copy_the_audio_route_plays(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the stored path is absent but the audio route resolves a copy [then] the clip source is that copy, [else stop]."""
    copy = tmp_path / "air-library" / "Music" / "11 Where Love Lives - Radio Edit.mp3"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(b"ID3" + b"\0" * 64)

    def _audio_route_pick(stable_id: str, **_kwargs: Any) -> PickedAudio:
        return PickedAudio(
            path=copy, media_type="audio/mpeg", kind="local", venue_key=None, venue_rank=None, source="track_locations"
        )

    monkeypatch.setattr(rb_vendor, "resolve_playable_audio", _audio_route_pick)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()), state=SimpleNamespace())

    source = sampler_clips.clip_source(cast(Any, request), "65af7144364d0ba358e233584d5becc5f2e0d8db", None)
    assert source == copy
