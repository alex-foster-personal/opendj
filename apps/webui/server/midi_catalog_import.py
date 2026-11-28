"""Draft an installed MIDI map from a deck-diagrams catalog device (#10089).

Two-tier rule (private-path-redacted): a ``vendor-pdf``
device's numbers were table-parsed from the vendor's MIDI message list, so its
bindings are imported verified and cite that PDF; a ``mixxx`` device's numbers
come from a community mapping and are imported unverified; a ``bootstrap-stub``
device holds invented codes and is refused.

A control becomes a binding only when ``midi_catalog_actions`` translates its
name and the result is a binding the runtime can register (right source kind,
no duplicate source). Every other control is kept as a hint, never guessed.
The deck of a deck-section row is its MIDI channel when that is 1-4, else 1.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from apps.webui.server.midi_catalog_actions import translate_control
from apps.webui.server.routes.midi_maps import Binding, CatalogQuality, MidiMapDoc

_RELATIVE_ACTIONS = frozenset({"browse_encoder", "deck_jog"})
_SOURCE_KINDS = frozenset({"note", "cc", "pitchbend"})


class CatalogStubError(ValueError):
    """The catalog device is a bootstrap stub: its codes were never parsed from a PDF."""

    code = "MIDI_CATALOG_STUB"


@dataclass(frozen=True)
class DraftHint:
    """A catalog control the draft could not place, kept so a human can bind it."""

    name: str
    label: str


@dataclass(frozen=True)
class DraftMap:
    doc: dict[str, Any]
    hints: list[DraftHint] = field(default_factory=list)


def _deck_for(row: Mapping[str, Any]) -> int:
    ch = row.get("ch")
    return ch if isinstance(ch, int) and 1 <= ch <= 4 else 1


def _provenance(midi_json: Mapping[str, Any], row: Mapping[str, Any], quality: CatalogQuality) -> dict[str, Any]:
    source = str(midi_json.get("source", ""))
    if quality == "vendor-pdf":
        notes = str(row.get("notes") or "").strip()
        return {"tier": "vendor-pdf", "cite": f"{source}: {notes}" if notes else source, "verified": True}
    return {"tier": "mixxx", "cite": source, "verified": False}


def _binding(midi_json: Mapping[str, Any], row: Mapping[str, Any], quality: CatalogQuality) -> Binding | None:
    kind = row.get("type")
    action = translate_control(row, _deck_for(row))
    if action is None or kind not in _SOURCE_KINDS:
        return None
    candidate = {
        "source": {"ch": row.get("ch"), "kind": kind, "id": 0 if kind == "pitchbend" else row.get("code")},
        "action": action,
        "relative": action["type"] in _RELATIVE_ACTIONS,
        "provenance": _provenance(midi_json, row, quality),
    }
    try:
        return Binding.model_validate(candidate)
    except ValidationError:
        return None


def _hint(row: Mapping[str, Any]) -> DraftHint:
    name = str(row.get("name") or "unnamed control")
    notes = str(row.get("notes") or "").strip()
    return DraftHint(name=name, label=f"{name}: {notes}" if notes else name)


def draft_map_from_catalog(
    midi_json: Mapping[str, Any], *, quality: CatalogQuality, map_id: str, name_match: str
) -> DraftMap:
    """The draft installed document for one catalog device, plus the controls it left unbound."""
    if quality == "bootstrap-stub":
        raise CatalogStubError(
            f"{midi_json.get('device', map_id)} is a bootstrap stub: its vendor PDF tables were "
            "never parsed, so its codes are invented and cannot be imported"
        )
    bindings: list[Binding] = []
    hints: list[DraftHint] = []
    seen: set[tuple[bool, int, str, int]] = set()
    for row in midi_json.get("controls", []):
        binding = _binding(midi_json, row, quality)
        key = None if binding is None else (binding.shift, binding.source.ch, binding.source.kind, binding.source.id)
        if binding is None or key in seen:
            hints.append(_hint(row))
            continue
        seen.add(key)
        bindings.append(binding)
    doc = MidiMapDoc(
        id=map_id,
        vendor=str(midi_json.get("vendor") or "unknown"),
        model=str(midi_json.get("device") or map_id),
        name_match=name_match,
        bindings=bindings,
    )
    return DraftMap(doc=doc.model_dump(by_alias=True, mode="json"), hints=hints)
