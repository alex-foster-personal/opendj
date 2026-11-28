"""Qualified instrument-cover brackets: junk qualifiers must not block cover detection."""

from __future__ import annotations

import pytest

from apps.tags import title_fix
from apps.tags.title_fix import Track


def _propose(title: str, artist: str) -> title_fix.Proposal:
    return title_fix.regex_propose(Track("t1", title, artist))


@pytest.mark.requirement("TAGS-15009")
def test_official_piano_cover_tags_and_goes_to_review() -> None:
    """[if] Song (Official Piano Cover) has a filled artist [then] cover+piano-cover tags and review, [else stop]."""
    proposal = _propose("Song (Official Piano Cover)", "Some Artist")
    assert "cover" in proposal.tags and "piano-cover" in proposal.tags
    assert proposal.review_reasons
    assert proposal.artist == "Some Artist"
    assert proposal.title == "Song (Official Piano Cover)"


@pytest.mark.requirement("TAGS-15009")
def test_kbps_guitar_cover_tags_and_goes_to_review() -> None:
    """[if] Song (320kbps Guitar Cover) has a filled artist [then] cover+guitar-cover tags and review, [else stop]."""
    proposal = _propose("Song (320kbps Guitar Cover)", "Some Artist")
    assert "cover" in proposal.tags and "guitar-cover" in proposal.tags
    assert proposal.review_reasons


@pytest.mark.requirement("TAGS-15009")
def test_ferwick_named_performer_cover_unchanged() -> None:
    """[if] Song - Fernwick Cover and artist lists Fernwick [then] named-performer cover still matches, [else stop]."""
    proposal = _propose("Song - Fernwick Cover", "Fernwick, Other")
    assert proposal.tags == ("cover",)
    assert proposal.artist == "Fernwick"
    assert proposal.original_artist == "Other"
    assert proposal.review_reasons


@pytest.mark.requirement("TAGS-15009")
def test_salute_and_recovery_never_cover_tag_or_review() -> None:
    """[if] title Salute or Recovery [then] no cover tag and no cover review reason, [else stop]."""
    for title in ("Salute", "Recovery"):
        proposal = _propose(title, "Pine Ogre")
        assert "cover" not in proposal.tags
        assert not any("cover" in reason for reason in proposal.review_reasons)
