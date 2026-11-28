"""Post-apply verification for parallel playlist copy."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from apps.shared.hashing import sha256_file

if TYPE_CHECKING:
    from apps.sync.usb.apply import ParallelApplyResult
    from apps.sync.usb.plan import ParallelCopyPlan


@dataclass(slots=True)
class StickReceipt:
    """Verification of one stick's job. ``ok`` only when every planned file checks out."""

    stick: str
    checked: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass(slots=True)
class JoinedReceipt:
    playlist: str
    sticks: dict[str, StickReceipt]
    omitted: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return bool(self.sticks) and not self.omitted and all(r.ok for r in self.sticks.values())


def verify_parallel_copy(
    plan: ParallelCopyPlan,
    applied: ParallelApplyResult | None = None,
    *,
    hasher=sha256_file,
) -> JoinedReceipt:
    """Re-read every planned file on every stick and join the verdicts.

    Fail closed: a stick is OK only when its job ran (when ``applied`` is
    given), every planned file exists and its bytes hash to the library hash.
    A missing file, a mismatch, an op with no expected hash, an unreadable file
    or a refused or failed job each mark that stick not OK, and any stick not
    OK makes the joined receipt not OK.
    """
    sticks: dict[str, StickReceipt] = {}
    for job in plan.jobs:
        receipt = StickReceipt(stick=job.stick)
        sticks[job.stick] = receipt
        if applied is not None:
            ran = applied.sticks.get(job.stick)
            if ran is None:
                receipt.problems.append("no apply result for this stick")
            elif ran.refused is not None:
                receipt.problems.append(f"refused: {ran.refused}")
            elif not ran.ok:
                receipt.problems.append("copy job reported a failure")
        for op in job.ops:
            receipt.checked += 1
            rel = op.dst_rel.as_posix()
            if not op.expected_hash:
                receipt.problems.append(f"no expected hash: {rel}")
                continue
            try:
                if not op.dst.is_file():
                    receipt.problems.append(f"missing: {rel}")
                    continue
                actual = hasher(op.dst)
            except OSError as exc:
                receipt.problems.append(f"unreadable: {rel}: {type(exc).__name__}")
                continue
            if actual != op.expected_hash:
                receipt.problems.append(f"mismatch: {rel}")
    return JoinedReceipt(playlist=plan.playlist, sticks=sticks, omitted=tuple(plan.omitted))
