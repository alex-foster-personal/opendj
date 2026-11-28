"""Pure HTTP summary models for cached own-fast structure."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from apps.analysis_structure.contract import OwnFastStructure

SectionFamily = Literal["edge", "rise", "drop", "calm", "body", "neutral"]

_FAMILY_BY_WORD: dict[str, SectionFamily] = {
    "intro": "edge",
    "outro": "edge",
    "start": "edge",
    "end": "edge",
    "buildup": "rise",
    "build": "rise",
    "build-up": "rise",
    "up": "rise",
    "pre-chorus": "rise",
    "prechorus": "rise",
    "drop": "drop",
    "chorus": "drop",
    "breakdown": "calm",
    "cooldown": "calm",
    "break": "calm",
    "down": "calm",
    "verse": "body",
    "bridge": "body",
    "inst": "body",
    "solo": "body",
}


class StructureSectionOut(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    label: str
    family: SectionFamily
    start_bar: int = Field(ge=0)
    confidence: float | None
    uncertain: bool


class StructureSummaryOut(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    source: Literal["own-fast"]
    sections: tuple[StructureSectionOut, ...]
    bars_to_first_drop: int | None = Field(default=None, ge=0)


class LibraryStructureOut(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    structures: dict[str, StructureSummaryOut | None]


def section_family(label: str) -> SectionFamily:
    """Map the first label token using the established waveform vocabulary."""
    words = label.strip().lower().replace("_", " ").split()
    word = words[0] if words else ""
    return _FAMILY_BY_WORD.get(word, "neutral")


def summarize_structure(structure: OwnFastStructure) -> StructureSummaryOut:
    """Project contract spans into the cache summary without reading any data."""
    section_rows: list[StructureSectionOut] = []
    for span in structure.spans:
        family = section_family(span.label)
        section_rows.append(
            StructureSectionOut(
                label=span.label,
                family=family,
                start_bar=span.start_bar,
                confidence=span.confidence,
                uncertain=span.uncertain or family == "neutral",
            )
        )
    sections = tuple(section_rows)
    first_drop = next(
        (
            moment.bar
            for moment in structure.moments
            if moment.kind == "drop" and not moment.fake and moment.number == 1
        ),
        None,
    )
    return StructureSummaryOut(
        source=structure.source,
        sections=sections,
        bars_to_first_drop=first_drop,
    )


__all__ = [
    "LibraryStructureOut",
    "SectionFamily",
    "StructureSectionOut",
    "StructureSummaryOut",
    "section_family",
    "summarize_structure",
]
