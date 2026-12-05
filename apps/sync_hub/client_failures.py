"""Declared spoke verification failures, including measured committed work."""

from __future__ import annotations

from apps.sync_hub import digest_diff, protocol
from apps.sync_hub.client_progress import SyncProgress


class SyncDigestMismatch(RuntimeError):
    """Spoke and hub still disagree after bounded, proven recovery."""

    def __init__(
        self,
        message: str,
        *,
        diff: tuple[digest_diff.DigestDiffRow, ...] = (),
        digests: tuple[protocol.SyncDigest, protocol.SyncDigest] | None = None,
        progress: SyncProgress | None = None,
    ) -> None:
        super().__init__(message)
        self.progress = progress
        self.reoffered = False
        self.diff = diff
        #: The (local, hub) digests that disagreed. ``None`` for a halt that is
        #: not a digest comparison (a refused push), which recovery then
        #: cannot attribute.
        self.digests = digests
        #: Tables whose digests differed; empty when ``digests`` is ``None``.
        self.divergent: tuple[str, ...] = () if digests is None else digests[0].divergent_tables(digests[1])


class SyncStillMoving(RuntimeError):
    """The fleet kept writing across the settle bound. NOT corruption.

    Distinct from :class:`SyncDigestMismatch` on purpose (round 3 finding
    R6): "another machine is still writing" and "the merge is wrong" must
    never share a message, or the one alarm ADR 04 c6 reserves for corruption
    stops being trustworthy. A caller retries this when the fleet is quiet.
    """

    def __init__(self, message: str, *, progress: SyncProgress | None = None) -> None:
        super().__init__(message)
        self.progress = progress
