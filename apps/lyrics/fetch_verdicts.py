"""Persistent line-fetch job outcomes for LRCLIB and ASR (LYRICS-07)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from apps.cloud.lyrics_asr_source import LYRICS_ASR_NOT_CONFIGURED
from apps.lyrics.asr_transport_state import asr_transport_configured
from apps.lyrics.json_parse import (
    non_empty_string,
    require_object,
    require_schema,
    write_json_compact_atomically,
)
from apps.shared.state.stable_id_paths import confined_stable_id_json_path

FETCH_VERDICT_SCHEMA = 1
FETCH_VERDICT_DIRNAME = "lyrics-fetch"

FetchOutcome = Literal["cached", "instrumental", "no_source"]
FetchSource = Literal["lrclib", "asr"]


@dataclass(frozen=True)
class FetchVerdict:
    stable_id: str
    outcome: FetchOutcome
    source: FetchSource | None
    vocals_sha256: str | None
    hub_code: str | None
    hub_message: str | None
    language_iso3: str | None
    recorded_at: str


def verdict_dir(data_dir: Path) -> Path:
    return data_dir / "state" / FETCH_VERDICT_DIRNAME


def verdict_path(data_dir: Path, stable_id: str) -> Path:
    return confined_stable_id_json_path(
        verdict_dir(data_dir),
        stable_id,
        directory_name=FETCH_VERDICT_DIRNAME,
    )


def load_verdict(data_dir: Path, stable_id: str) -> FetchVerdict | None:
    path = verdict_path(data_dir, stable_id)
    if not path.is_file():
        return None
    return _parse(json.loads(path.read_text(encoding="utf-8")), path)


def write_verdict(data_dir: Path, verdict: FetchVerdict) -> None:
    path = verdict_path(data_dir, verdict.stable_id)
    payload = {
        "schema": FETCH_VERDICT_SCHEMA,
        "stable_id": verdict.stable_id,
        "outcome": verdict.outcome,
        "source": verdict.source,
        "vocals_sha256": verdict.vocals_sha256,
        "hub_code": verdict.hub_code,
        "hub_message": verdict.hub_message,
        "language_iso3": verdict.language_iso3,
        "recorded_at": verdict.recorded_at,
    }
    write_json_compact_atomically(path, payload)


def is_terminal_fresh(
    verdict: FetchVerdict,
    current_vocals_sha256: str | None,
    *,
    data_dir: Path | None = None,
) -> bool:
    """Return whether a stored verdict suppresses another lyrics job attempt.

    LYRICS-NOASR: a ``no_source`` recorded because this install has no CloudSync
    hub stays final only while that is still true, so connecting CloudSync
    later re-asks ASR for every such track. Without ``data_dir`` the install
    cannot be checked, so the verdict is not treated as final.
    """
    if verdict.outcome in ("cached", "instrumental"):
        return True
    if verdict.outcome == "no_source":
        if verdict.vocals_sha256 != current_vocals_sha256:
            return False
        if verdict.hub_code == LYRICS_ASR_NOT_CONFIGURED:
            return data_dir is not None and not asr_transport_configured(data_dir)
        return True
    return False


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: Any, path: Path) -> FetchVerdict:
    label = "lyrics-fetch entry"
    entry = require_object(value, path, entry_label=label)
    require_schema(entry, path, FETCH_VERDICT_SCHEMA, entry_label=label)
    stable_id = non_empty_string(entry, "stable_id", path, entry_label=label)
    outcome = entry.get("outcome")
    if outcome not in ("cached", "instrumental", "no_source"):
        raise ValueError(f"lyrics-fetch entry {path} has invalid outcome")
    source = entry.get("source")
    if source is not None and source not in ("lrclib", "asr"):
        raise ValueError(f"lyrics-fetch entry {path} has invalid source")
    vocals_sha256 = entry.get("vocals_sha256")
    if vocals_sha256 is not None and (
        not isinstance(vocals_sha256, str) or len(vocals_sha256) != 64
    ):
        raise ValueError(f"lyrics-fetch entry {path} has invalid vocals_sha256")
    hub_code = entry.get("hub_code")
    if hub_code is not None and not isinstance(hub_code, str):
        raise ValueError(f"lyrics-fetch entry {path} has invalid hub_code")
    hub_message = entry.get("hub_message")
    if hub_message is not None and not isinstance(hub_message, str):
        raise ValueError(f"lyrics-fetch entry {path} has invalid hub_message")
    language_iso3 = entry.get("language_iso3")
    if language_iso3 is not None and not isinstance(language_iso3, str):
        raise ValueError(f"lyrics-fetch entry {path} has invalid language_iso3")
    recorded_at = non_empty_string(entry, "recorded_at", path, entry_label=label)
    return FetchVerdict(
        stable_id=stable_id,
        outcome=outcome,
        source=source,
        vocals_sha256=vocals_sha256,
        hub_code=hub_code,
        hub_message=hub_message,
        language_iso3=language_iso3,
        recorded_at=recorded_at,
    )


__all__ = [
    "FetchOutcome",
    "FetchSource",
    "FetchVerdict",
    "is_terminal_fresh",
    "load_verdict",
    "utc_now_iso",
    "verdict_dir",
    "verdict_path",
    "write_verdict",
]
