"""Drafting an installed MIDI map from a deck-diagrams catalog device (#15509, parent #10089)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from apps.webui.server.midi_catalog_actions import translate_control
from apps.webui.server.midi_catalog_import import CatalogStubError, draft_map_from_catalog
from apps.webui.server.routes.midi_maps import MidiMapDoc, _catalog_quality

DEVICES = Path(__file__).resolve().parents[2] / "tools" / "deck-diagrams" / "devices"


def _catalog(device_id: str) -> dict[str, Any]:
    return json.loads((DEVICES / device_id / "midi.json").read_text(encoding="utf-8"))


def test_vendor_pdf_device_drafts_a_valid_verified_map() -> None:
    """[if] ddj-flx4 is drafted as vendor-pdf [then] the doc validates and every binding is verified vendor-pdf citing the PDF, [else stop]."""
    midi = _catalog("ddj-flx4")
    assert _catalog_quality(midi) == "vendor-pdf"
    draft = draft_map_from_catalog(midi, quality="vendor-pdf", map_id="ddj-flx4", name_match="DDJ-FLX4")
    MidiMapDoc.model_validate(draft.doc)
    bindings = draft.doc["bindings"]
    assert bindings
    for binding in bindings:
        assert binding["provenance"]["tier"] == "vendor-pdf"
        assert binding["provenance"]["verified"] is True
        assert midi["source"] in binding["provenance"]["cite"]


def test_bootstrap_stub_device_is_refused_naming_the_unparsed_pdf() -> None:
    """[if] the device grades bootstrap-stub [then] CatalogStubError (MIDI_CATALOG_STUB) says the PDF tables were never parsed, [else stop]."""
    midi = _catalog("ddj-400")
    assert _catalog_quality(midi) == "bootstrap-stub"
    with pytest.raises(CatalogStubError, match="PDF tables were never parsed") as raised:
        draft_map_from_catalog(midi, quality="bootstrap-stub", map_id="ddj-400", name_match="DDJ-400")
    assert raised.value.code == "MIDI_CATALOG_STUB"
