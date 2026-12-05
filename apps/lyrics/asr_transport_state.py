"""Whether this install can reach the CloudSync hub for ASR lyrics (LYRICS-NOASR).

Shared by the ASR provider (which refuses with ``LYRICS_ASR_NOT_CONFIGURED``)
and the fetch-verdict freshness rule (which keeps that refusal final only while
the install stays unconfigured), so the two can never disagree.

Requirements (mini-PRD):
  ✔︎ ✅ 🎯 one predicate for "ASR has a transport here"
    [if] CloudSync is not configured [then] False
    [if] CloudSync is configured but the spoke credential cannot be read [then] False
    [if] CloudSync is configured with a readable credential [then] True
"""

from __future__ import annotations

from pathlib import Path

from apps.sync_hub import config as sync_config
from apps.sync_hub import spoke_credential


def asr_transport_configured(data_dir: Path) -> bool:
    """True when a hub URL and a readable spoke credential exist for ASR fetches."""
    effective = sync_config.resolve_config(data_dir)
    if not effective.configured or effective.hub_url is None:
        return False
    try:
        spoke_credential.read_credential(data_dir)
    except spoke_credential.SpokeCredentialError:
        return False
    return True
