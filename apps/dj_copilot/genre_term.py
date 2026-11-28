"""Pure canonical genre matching for suggest-next (issue #15713)."""

from __future__ import annotations

from apps.genre_infer.taxonomy import canonical
from apps.shared.harmonic import TrackFeature


def genre_term(current: TrackFeature, candidate: TrackFeature) -> float | None:
    """Return 1.0 for equal known genres, 0.0 for different ones, else None."""
    if current.genre is None or candidate.genre is None:
        return None
    current_genre = canonical(current.genre)
    candidate_genre = canonical(candidate.genre)
    if current_genre is None or candidate_genre is None:
        return None
    return 1.0 if current_genre == candidate_genre else 0.0
