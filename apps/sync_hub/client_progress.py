"""Measured committed work carried by a failed digest verification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from apps.sync_hub.digest_diff import MESSAGE_BUDGET

if TYPE_CHECKING:
    from apps.sync_hub.client_rounds import _Round
    from apps.sync_hub.engine import Watermark


@dataclass(frozen=True)
class SyncProgress:
    """Offers differ from accepted writes; pulls differ from applied writes."""

    hub_machine_id: str
    pushed: int = 0
    accepted: int = 0
    rejected: int = 0
    pulled: int = 0
    applied: int = 0
    rounds: int = 0
    last_push_seq: int | None = None
    last_pull_seq: int | None = None

    def message(self) -> str:
        return (
            f"Committed progress: offered {self.pushed}, accepted pushes {self.accepted}, "
            f"rejected {self.rejected}, pulled {self.pulled}, applied pulls {self.applied}; "
            f"{self.rounds} completed round(s). Accepted pushes/applied pulls already committed; "
            "failed verification did not undo them. "
        )


def from_rounds(
    hub_machine_id: str,
    rounds: list[_Round],
    watermark: Watermark,
    partial: SyncProgress | None,
) -> SyncProgress:
    """Aggregate completed rounds once, plus a push acknowledged before a halt."""
    tail = partial or SyncProgress(hub_machine_id)
    return SyncProgress(
        hub_machine_id=hub_machine_id,
        pushed=sum(r.pushed for r in rounds) + tail.pushed,
        accepted=sum(r.push.accepted for r in rounds) + tail.accepted,
        rejected=sum(r.push.rejected for r in rounds) + tail.rejected,
        pulled=sum(r.pull.pulled for r in rounds) + tail.pulled,
        applied=sum(r.pull.applied for r in rounds) + tail.applied,
        rounds=len(rounds),
        last_push_seq=watermark.last_push_seq if rounds else None,
        last_pull_seq=watermark.last_pull_seq if rounds else None,
    )


def with_progress(message: str, progress: SyncProgress, *, reoffered: bool) -> str:
    """Keep progress ahead of parseable row samples and within the message budget."""
    if reoffered:
        message = message.replace(
            "No repair attempted;", "Bounded unlogged-row re-offer attempted; unresolved mismatch;"
        )
    return (progress.message() + message)[:MESSAGE_BUDGET]
