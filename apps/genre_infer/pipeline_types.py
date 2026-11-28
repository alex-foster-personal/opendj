"""Genre inference pipeline types and outcome constants."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import providers

OTHER_TITLES_MAX = 10
DEFAULT_WORKERS = 8
# Owner constraint (Mon 12 Oct 2026): under $1 per 1,000 tracks.
COST_CEILING_USD_PER_1K = 1.0
OUTCOME_DONE = "done"
OUTCOME_UP_TO_DATE = "up_to_date"
OUTCOME_SKIPPED = "skipped"
OUTCOME_FAILED = "failed"
OUTCOME_CANCELLED = "cancelled"
SKIP_NO_ARTIST_TITLE = "no_artist_title"
SKIP_NOT_A_TRACK = "not_in_library"
SKIP_HAS_CHOSEN_GENRE = "has_chosen_genre"
SKIP_GENRE_JOB_ACTIVE = "genre_job_active"
# The track's title or artists changed while the models were being asked about its old ones.
FAIL_RETAGGED = "retagged while it was being asked; ask again"


@dataclass(frozen=True)
class TrackResult:
    stable_id: str
    outcome: str
    reason: str | None = None
    genre: str | None = None
    confidence: float | None = None
    rule: str | None = None
    cost_usd: float = 0.0
    paid_search: bool = False
    search_cost_usd: float = 0.0
    #: GENRE-08: the requested duplicate whose ask this track shares; nothing was paid for this one.
    shared_from: str | None = None


@dataclass
class RunSummary:
    results: list[TrackResult] = field(default_factory=list)

    def count(self, outcome: str) -> int:
        return sum(1 for r in self.results if r.outcome == outcome)

    @property
    def cost_usd(self) -> float:
        return round(sum(r.cost_usd for r in self.results), 6)

    @property
    def paid_searches(self) -> int:
        return sum(1 for r in self.results if r.paid_search)

    @property
    def search_cost_usd(self) -> float:
        return round(sum(r.search_cost_usd for r in self.results), 6)

    @property
    def asked(self) -> int:
        """Tracks a call was made for: a duplicate sharing another track's ask is not one."""
        return sum(
            1
            for r in self.results
            if r.shared_from is None and r.outcome in (OUTCOME_DONE, OUTCOME_FAILED, OUTCOME_CANCELLED)
        )

    @property
    def shared(self) -> int:
        """Requested tracks that shared a duplicate's ask instead of paying for their own."""
        return sum(1 for r in self.results if r.shared_from is not None)

    def _per_1k(self, usd: float) -> float | None:
        return None if self.asked == 0 else round(1000 * usd / self.asked, 4)

    @property
    def cost_per_1k_usd(self) -> float | None:
        """Measured model cost plus searches at the configured price, per 1,000 tracks asked."""
        return self._per_1k(self.cost_usd)

    @property
    def model_cost_per_1k_usd(self) -> float | None:
        """The models alone (as billed by OpenRouter), per 1,000 tracks asked."""
        return self._per_1k(self.cost_usd - self.search_cost_usd)

    def as_dict(self) -> dict[str, Any]:
        return {
            "tracks": len(self.results),
            "done": self.count(OUTCOME_DONE),
            "up_to_date": self.count(OUTCOME_UP_TO_DATE),
            "skipped": self.count(OUTCOME_SKIPPED),
            "failed": self.count(OUTCOME_FAILED),
            "cancelled": self.count(OUTCOME_CANCELLED),
            "asked": self.asked,
            "shared_with_duplicates": self.shared,
            "paid_searches": self.paid_searches,
            "cost_usd": self.cost_usd,
            "search_cost_usd": self.search_cost_usd,
            "search_usd_per_search": providers.serper_usd_per_search(),
            "cost_per_1k_usd": self.cost_per_1k_usd,
            "model_cost_per_1k_usd": self.model_cost_per_1k_usd,
            "cost_ceiling_usd_per_1k": COST_CEILING_USD_PER_1K,
            "results": [r.__dict__ for r in self.results],
        }
