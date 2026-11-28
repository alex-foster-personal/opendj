"""Boundary cases for title-fix duration: long recording (ms) and gig sting length."""

from __future__ import annotations

from dataclasses import replace

import pytest

from apps.tags.title_fix import _describe_project, project_rules, provenance_tags, regex_propose
from apps.webui.server.title_fix_service import _scan_track


@pytest.mark.requirement("TFIX-07")
def test_long_recording_over_20_min_tags_dj_mix_not_at_exactly_20_min() -> None:
    """[if] duration exceeds 20 min [then] the mix tag is proposed, [else stop]."""
    track, _ = _scan_track("s1", "Afternoon Mix", "[]", None, 1_200_500, "Library/mix.wav")
    assert track.length_s == 1200.5
    tags_over = provenance_tags(track, False)
    assert "dj-mix" in tags_over
    assert "live-set" not in tags_over

    track_exact, _ = _scan_track("s2", "Afternoon Mix", "[]", None, 1_200_000, "Library/mix.wav")
    assert track_exact.length_s == 1200.0
    tags_exact = provenance_tags(track_exact, False)
    assert "dj-mix" not in tags_exact
    assert "live-set" not in tags_exact

    assert "1200.5 s" in _describe_project(track)


@pytest.mark.requirement("TAGS-16687")
@pytest.mark.parametrize(
    ("title", "expected_tag"),
    [("Evening Live Set", "live-set"), ("Afternoon Mix", "dj-mix")],
)
@pytest.mark.parametrize(
    ("duration_ms", "artists_json", "expected_artist", "expected_length_s", "qualifies"),
    [
        pytest.param(1_200_001, "[]", "", 1200.001, True, id="one-ms-over"),
        pytest.param(1_200_000, "[]", "", 1200.0, False, id="exact-threshold"),
        pytest.param(None, "[]", "", None, False, id="unknown-duration"),
        pytest.param(1_320_000, '["Example Artist"]', "Example Artist", 1320.0, False, id="filled-artist"),
    ],
)
def test_long_recording_proposal_duration_boundary(
    title: str,
    expected_tag: str,
    duration_ms: int | None,
    artists_json: str,
    expected_artist: str,
    expected_length_s: float | None,
    qualifies: bool,
) -> None:
    """[if] a blank-artist track is over 20 min [then] propose its long-recording tag, [else stop]."""
    track, _ = _scan_track("boundary", title, artists_json, None, duration_ms, "Library/mix.wav")
    assert track.artist == expected_artist
    if expected_length_s is None:
        assert track.length_s is None
    else:
        assert track.length_s == pytest.approx(expected_length_s)

    expected_tags = {expected_tag} if qualifies else set()
    long_recording_tags = {"live-set", "dj-mix"}
    assert long_recording_tags.intersection(provenance_tags(track, False)) == expected_tags
    assert long_recording_tags.intersection(regex_propose(track).tags) == expected_tags


@pytest.mark.requirement("TFIX-07")
def test_lossless_bare_clip_just_under_sting_max_is_still_gig_intro_or_sting() -> None:
    """[if] a lossless bare clip is just under STING_MAX_S [then] gig-intro-or-sting still fires, [else stop]."""
    track, _ = _scan_track("s3", "Segment", "[]", None, 19_999, "Library/clip.wav")
    bare = replace(track, album="", label="", year=0)
    strong, _weak = project_rules(bare)
    assert "gig-intro-or-sting" in strong
