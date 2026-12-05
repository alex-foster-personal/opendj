"""LYRICS-17214: record "no CloudSync hub here" as a lyrics answer, not a failed job.

Requirements (mini-PRD):
  ✔︎ ✅ 🎯 a missing ASR transport is a no_source verdict
    [if] the ASR fetch refuses with LYRICS_ASR_NOT_CONFIGURED [then] a no_source verdict is written and returned
    [if] the ASR fetch fails with any other code [then] the error is re-raised (retryable), no verdict
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from apps.cloud.lyrics_asr_source import LYRICS_ASR_NOT_CONFIGURED
from apps.lyrics.asr_source import LyricsAsrFetchError
from apps.lyrics.fetch_verdicts import FetchVerdict, utc_now_iso, write_verdict

if TYPE_CHECKING:
    from apps.lyrics.service import FetchResult


def record_no_transport_or_raise(
    data_dir: Path,
    stable_id: str,
    vocals_sha256: str | None,
    exc: LyricsAsrFetchError,
    result_type: type[FetchResult],
) -> FetchResult:
    """Write the no_source verdict for an unconfigured install, else re-raise ``exc``."""
    if exc.code != LYRICS_ASR_NOT_CONFIGURED:
        raise exc
    write_verdict(
        data_dir,
        FetchVerdict(
            stable_id=stable_id,
            outcome="no_source",
            source=None,
            vocals_sha256=vocals_sha256,
            hub_code=exc.code,
            hub_message=exc.message,
            language_iso3=None,
            recorded_at=utc_now_iso(),
        ),
    )
    return result_type(outcome="no_source", hub_code=exc.code, hub_message=exc.message)
