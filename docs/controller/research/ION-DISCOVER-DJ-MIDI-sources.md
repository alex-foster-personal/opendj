# ION Discover DJ MIDI sources (research note)

Recorded Tue 10 Nov 2026 for issue #10849 (SPRINT400-A20). Theory-first: no unit was
connected. Only numbers derived from the vendor documents live in the repository; no vendor
PDF is committed.

## The finding: no published MIDI chart

ION Audio never published a MIDI implementation chart, MIDI message list or MIDI map for the
Discover DJ. Checked Tue 10 Nov 2026:

| Where | What was there |
| --- | --- |
| https://www.ionaudio.com/products/details/discover-dj and `/products/discover-dj` | HTTP 404 (current site) |
| https://web.archive.org/web/20110430201422/http://www.ionaudio.com:80/products/details/discover-dj | Archived product page linking exactly two documents: the Quickstart Guide and a one-page product overview |
| ION downloads directory (Wayback CDX on `ionaudio.com/downloads/*`, filtered to "discover") | `Discover_Drums_USB_-_MIDI_Implementation_Chart_-_v1.0.pdf` for another product; **no** MIDI chart or MIDI map for Discover DJ |
| Quickstart Guide v1.0 | URL `http://www.ionaudio.com/downloads/DISCOVER%20DJ%20Quickstart%20Guide%20-%20v1.0.pdf` (Wayback id capture 20110515200606). 16 pages, 1,412,190 bytes, PDF Title "DISCOVER DJ Quickstart Guide - v1.0", Author ION Audio, created 31 Jul 2009, modified 15 Dec 2009. sha256 `7e43d472db273bac0ecc57770e589470ce28a2843957856037f29fc78f6b05dc`. Getting started (install MixVibes Cross, plug in USB) and a numbered Top Panel Features list in six languages. No MIDI chart, no note, CC or hex numbers, no USB device name |
| Product overview | URL `http://www.ionaudio.com/downloads/discoverdj_2009_ion_product_overview.pdf` (Wayback id capture 20110627192411). 1 page, 173,964 bytes, sha256 `b474a915634725c2a44449d62233401178cb363f6be18b391b23b1a824455603`. Marketing sheet; its only interface line is "Plug-and-play USB connection". No MIDI data |
| Third-party mirrors (manua.ls, manualsdir, manuals.plus, manualmachine) | The same quickstart, or 403; none carries a MIDI chart |

The bundled software was MixVibes Cross, which ships its own controller XML. That XML is a
third-party app mapping, not a manufacturer chart, so it is no source either (see below).

## Sources not used

- Mixxx `Ion Discover DJ.midi.xml` (GPL; the clean-room rule allows it only as a cross-check
  of a chart wire, and there is no chart).
- `tools/deck-diagrams/devices/ion-discover-dj/midi.json` (a Mixxx ingest, not a wire source).
- MixVibes Cross bundled controller XML (third-party app mapping, not a manufacturer publication).
- VirtualDJ and forum byte traces (community reverse engineering).

## Practice panel descriptions

Reviewed Wed 25 Nov 2026 for #10935: the Quickstart Guide's English transport list on PDF
page 4 conflicts with its drawing. The Spanish and French sections on PDF pages 6 and 8
match the drawing: callout 4 is PLAY/PAUSE (pausing sets the cue point), 5 is CUE and 6 is
REV (reverse playback). The replica uses those descriptions. A readable copy of the
manufacturer's guide is at https://assets.sonicelectronix.com/manuals/ion/discoverdj.pdf;
its text was inspected through the browser, but this copy's checksum was not verified.

## Consequence

- No wired or live map and no `apps/audio-engine/maps/device-maps.json` entry. Issue #10935
  ships a layout-only practice map, `ION_DISCOVER_DJ_MAP` in
  `apps/webui/frontend/src/lib/rb/midi/maps/ion-discover-dj.ts` (no bindings, no hints,
  `live: false`, a `nameMatch` that matches no port, never registered for WebMIDI or exported),
  and an all-unwired `panel.json` traced from the quickstart page 3 drawing by
  `tools/deck-diagrams/scripts/build_ion_discover_dj_panel.py` (every `midi` and `shift_midi`
  is null).
- Guard: `apps/webui/frontend/tests/unit/midi-map-ion-discover-dj.test.mjs` (a Discover DJ map
  may exist only while it has no binding and no hint).
- Unblocking needs a hardware capture (`tools/controller-probe/capture.py`, the TIER 3 path in
  `(private path)`) or an ION/inMusic publication. The capture
  must also record the USB port name the unit announces, because no ION document gives one,
  and any future `nameMatch` must exclude `ion-discover-dj-pro` (catalog id rank 158, model
  "Ion-Discover-DJ-Pro").
