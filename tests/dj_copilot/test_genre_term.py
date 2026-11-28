"""Pure genre matching for issue #15713.

[if] genres are absent or unknown [then] the genre term is unscored, [else stop].
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from apps.dj_copilot.genre_term import genre_term
from apps.shared.harmonic import TrackFeature

pytestmark = pytest.mark.requirement("AI-01")

TECHNO = "Techno (Peak Time / Driving)"


def _feature(genre: str | None) -> TrackFeature:
    return TrackFeature("track", "Artist", 128.0, "8A", 5, genre=genre)


@pytest.mark.parametrize(
    ("current", "candidate"),
    [
        (TECHNO, TECHNO),
        (TECHNO.lower(), TECHNO),
        (TECHNO, "  tEcHnO (pEaK tImE / dRiViNg)  "),
        (" Tech House ", "TECH HOUSE"),
    ],
)
def test_same_canonical_genre_scores_one(current: str, candidate: str) -> None:
    """[if] known genres canonicalize equally [then] the term is 1.0, [else stop]."""
    assert genre_term(_feature(current), _feature(candidate)) == 1.0


@pytest.mark.parametrize("genres", [(TECHNO, "Tech House"), ("Tech House", TECHNO)])
def test_different_known_genres_score_zero(genres: tuple[str, str]) -> None:
    """[if] known genres differ [then] the term is 0.0, [else stop]."""
    assert genre_term(_feature(genres[0]), _feature(genres[1])) == 0.0


@pytest.mark.parametrize("missing", [None, "Unknown genre", "", "   "])
def test_missing_or_unknown_genres_are_unscored(missing: str | None) -> None:
    """[if] either genre is missing or unknown [then] the term is None, [else stop]."""
    assert genre_term(_feature(missing), _feature(TECHNO)) is None
    assert genre_term(_feature(TECHNO), _feature(missing)) is None
    assert genre_term(_feature(missing), _feature(missing)) is None


def test_existing_positional_constructors_keep_their_meaning() -> None:
    """[if] callers omit genre [then] old positional fields retain their values, [else stop]."""
    minimal = TrackFeature("track", "Artist", 128.0, "8A", 5)
    assert minimal.genre is None
    played_at = datetime(2026, 1, 1, tzinfo=UTC)
    full = TrackFeature("track", "Artist", 128.0, "8A", 5, "Title", played_at, True)
    assert full.genre is None
    assert full.title == "Title"
    assert full.last_played_at == played_at
    assert full.never_played is True
