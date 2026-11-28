"""Read-only summaries of current own-fast sidecars.

This module deliberately reads the cached producer output only. It never checks
the current audio or grid, starts analysis, publishes an event, or changes a
sidecar. The delivery layer reaches it through ``contract`` and ``http``.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from . import fast_sidecar
from .contract import (
    OwnFastSectionSpan,
    OwnFastStructure,
    StructureMoment,
    validate_stable_id,
)
from .drop_events import mark_drops
from .fast_segment import NOVELTY_MIN, PRODUCER, PRODUCER_VERSION

log = logging.getLogger(__name__)


def _confidence(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        normalized = float(value)
    except (OverflowError, ValueError):
        return None
    return normalized if math.isfinite(normalized) and normalized >= 0.0 else None


def _finite_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        normalized = float(value)
    except (OverflowError, ValueError):
        return None
    return normalized if math.isfinite(normalized) else None


def _valid_sections(sections: object) -> list[dict[str, Any]] | None:
    if not isinstance(sections, list) or not sections:
        return None
    copied: list[dict[str, Any]] = []
    previous_bar = -1
    previous_start = -math.inf
    for index, section in enumerate(sections):
        if not isinstance(section, dict):
            return None
        start = section.get("start_s")
        end = section.get("end_s")
        start_bar = section.get("start_bar")
        label = section.get("label")
        start_value = _finite_number(start)
        end_value = _finite_number(end)
        if (
            start_value is None
            or start_value < 0.0
            or end_value is None
            or end_value <= start_value
            or isinstance(start_bar, bool)
            or not isinstance(start_bar, int)
            or start_bar < 0
            or not isinstance(label, str)
            or start_value < previous_start
            or start_bar <= previous_bar
            or (index == 0 and start_bar != 0)
        ):
            return None
        previous_start = start_value
        previous_bar = start_bar
        copied.append(dict(section))
    return copied


def _moments(sections: list[dict[str, Any]]) -> tuple[StructureMoment, ...] | None:
    try:
        raw_moments = mark_drops(sections)
        return tuple(
            StructureMoment(
                kind=moment["kind"],
                bar=moment["bar"],
                number=moment.get("number"),
                fake=moment.get("fake", False),
            )
            for moment in raw_moments
        )
    except (KeyError, TypeError, ValueError, ValidationError) as exc:
        log.error("own-fast cache sections cannot derive moments: %s", exc)
        return None


def read_cached_own_fast(stable_id: str, data_dir: Path) -> OwnFastStructure | None:
    """Read a usable current own-fast sidecar, returning ``None`` for a cache miss.

    This is an inventory of cached analysis, not a claim that the current audio
    bytes or selected beatgrid still match the sidecar. In particular, it does
    not call ``_is_current`` or ``_cut_from_current_audio`` and never schedules
    work or quarantines a malformed file.
    """
    validate_stable_id(stable_id)
    try:
        doc = fast_sidecar._load(data_dir, stable_id, quarantine_corrupt=False)
    except fast_sidecar.CacheUnreadable as exc:
        log.error("own-fast cache unreadable for %s: %s", stable_id, exc)
        return None
    if doc is None or doc.get("status") != "ok":
        return None
    if doc.get("producer") != PRODUCER or doc.get("producer_version") != PRODUCER_VERSION:
        log.info("own-fast cache for %s is from an old producer", stable_id)
        return None
    sections = _valid_sections(doc.get("sections"))
    if sections is None:
        log.error("own-fast cache for %s has invalid section order or bars", stable_id)
        return None
    moments = _moments([dict(section) for section in sections])
    if moments is None:
        return None
    try:
        spans = tuple(
            OwnFastSectionSpan(
                label=(
                    section["dj_label"]
                    if isinstance(section.get("dj_label"), str) and section["dj_label"].strip()
                    else section["label"]
                ),
                start_bar=section["start_bar"],
                confidence=_confidence(section.get("confidence")),
                uncertain=(
                    section["start_bar"] != 0
                    and ((confidence := _confidence(section.get("confidence"))) is None or confidence < NOVELTY_MIN)
                ),
            )
            for section in sections
        )
        return OwnFastStructure(source="own-fast", spans=spans, moments=moments)
    except (KeyError, TypeError, ValueError, ValidationError) as exc:
        log.error("own-fast cache for %s has invalid summary data: %s", stable_id, exc)
        return None


__all__ = ["read_cached_own_fast"]
