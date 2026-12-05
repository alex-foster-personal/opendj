"""Machine-local incoming-pull forecasts, independent of completed sync attempts."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

FORECAST_FILENAME = "sync-incoming-forecast.json"
FORECAST_SAMPLE_LIMIT = 20
FORECAST_SCOPE = "incoming_pull_only"


class SyncForecastError(ValueError):
    """A persisted forecast is malformed or cannot be read/written."""


@dataclass(frozen=True)
class ForecastSample:
    stable_id: str
    title: str
    artists: tuple[str, ...]

    def to_wire(self) -> dict[str, object]:
        return {"stable_id": self.stable_id, "title": self.title, "artists": list(self.artists)}

    @classmethod
    def from_wire(cls, entry: object) -> ForecastSample:
        if not isinstance(entry, dict) or set(entry) != {"stable_id", "title", "artists"}:
            raise SyncForecastError("invalid forecast sample")
        if not isinstance(entry["stable_id"], str) or not isinstance(entry["title"], str):
            raise SyncForecastError("invalid forecast sample text")
        artists = entry["artists"]
        if not isinstance(artists, list) or not all(isinstance(artist, str) for artist in artists):
            raise SyncForecastError("invalid forecast sample artists")
        return cls(entry["stable_id"], entry["title"], tuple(artists))


@dataclass(frozen=True)
class IncomingForecast:
    """Observed distinct incoming live track IDs at one hub fence.

    Even a complete forecast excludes later outgoing pushes and their consequences.
    """

    created_at: str
    peer: str
    generation: str
    reason: Literal["first_sync", "stale_sync", "generation_reset", "unknown_age"]
    previous_sync_at: str | None
    source_pull_seq: int
    observed_hub_seq: int
    observed_end_seq: int
    local_seq: int
    status: Literal["complete", "moving", "incomplete"]
    age_status: Literal["known", "unknown"]
    adds: int
    collapses: int
    held: int
    samples: dict[str, tuple[ForecastSample, ...]]
    scope: str = FORECAST_SCOPE

    def __post_init__(self) -> None:
        if self.reason not in ("first_sync", "stale_sync", "generation_reset", "unknown_age"):
            raise SyncForecastError("invalid forecast reason")
        if self.status not in ("complete", "moving", "incomplete") or self.age_status not in ("known", "unknown"):
            raise SyncForecastError("invalid forecast status")
        if self.scope != FORECAST_SCOPE:
            raise SyncForecastError("invalid forecast scope")
        self._validate_counts()
        self._validate_samples()
        if not all(isinstance(value, str) and value for value in (self.created_at, self.peer, self.generation)):
            raise SyncForecastError("forecast requires creation time, peer and generation")
        if self.previous_sync_at is not None and not isinstance(self.previous_sync_at, str):
            raise SyncForecastError("invalid previous sync time")

    def _validate_counts(self) -> None:
        for field in (
            "source_pull_seq",
            "observed_hub_seq",
            "observed_end_seq",
            "local_seq",
            "adds",
            "collapses",
            "held",
        ):
            value = getattr(self, field)
            if type(value) is not int or value < 0:
                raise SyncForecastError(f"invalid forecast count {field}")

    def _validate_samples(self) -> None:
        if set(self.samples) != {"adds", "collapses", "held"}:
            raise SyncForecastError("invalid forecast sample categories")
        for category, samples in self.samples.items():
            if len(samples) > min(FORECAST_SAMPLE_LIMIT, getattr(self, category)):
                raise SyncForecastError("forecast samples exceed category count or sample limit")

    def to_wire(self) -> dict[str, Any]:
        wire = asdict(self)
        wire["samples"] = {key: [sample.to_wire() for sample in samples] for key, samples in self.samples.items()}
        return wire

    @classmethod
    def from_wire(cls, value: object) -> IncomingForecast:
        if not isinstance(value, dict) or set(value) != set(cls.__dataclass_fields__):
            raise SyncForecastError("forecast fields do not match the report schema")
        payload = dict(value)
        raw_samples = payload.get("samples")
        if not isinstance(raw_samples, dict):
            raise SyncForecastError("forecast samples must be an object")
        samples: dict[str, tuple[ForecastSample, ...]] = {}
        for category, entries in raw_samples.items():
            if not isinstance(entries, list):
                raise SyncForecastError("forecast sample category must be an array")
            samples[category] = tuple(ForecastSample.from_wire(entry) for entry in entries)
        payload["samples"] = samples
        return cls(**payload)


def read_forecast(data_dir: Path) -> IncomingForecast | None:
    path = Path(data_dir) / FORECAST_FILENAME
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise SyncForecastError(f"cannot read incoming forecast: {exc}") from exc
    try:
        return IncomingForecast.from_wire(json.loads(raw))
    except json.JSONDecodeError as exc:
        raise SyncForecastError("incoming forecast is not JSON") from exc


def write_forecast(data_dir: Path, report: IncomingForecast) -> None:
    path = Path(data_dir) / FORECAST_FILENAME
    temporary = path.with_suffix(".json.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(report.to_wire(), sort_keys=True), encoding="utf-8", newline="\n")
        os.replace(temporary, path)
    except OSError as exc:
        raise SyncForecastError(f"cannot persist incoming forecast: {exc}") from exc
