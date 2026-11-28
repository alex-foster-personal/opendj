# Traktor Kontrol X1 MK2 sources (research note)

Recorded Tue 24 Nov 2026 for issue #10795 (app MIDI map for `traktor-x1-mk2`). Theory-first: no hardware was connected.

## Verdict

Native Instruments publishes no MIDI implementation chart for the X1 MK2, so no clean-room app map with live
bindings can be written yet. The binding-free map moves into the X1 MK2 practice-replica follow-up, the way the
S4 MK3 map landed (see [TRAKTOR-KONTROL-S4-MK3-Sources.md](TRAKTOR-KONTROL-S4-MK3-Sources.md)).

## Official sources

| Field | Value |
| --- | --- |
| Manual | https://www.native-instruments.com/fileadmin/ni_media/downloads/manuals/traktor/TRAKTOR_KONTROL_X1_MK2_Manual_English.pdf |
| Filename | `TRAKTOR_KONTROL_X1_MK2_Manual_English.pdf` (52 pages, 2,517,606 bytes, document version 1.0, 08/2013) |
| sha256 | `23732a0f36f0b368bf57e637ec73af91654fd0d8d00b6b42c524c73b3ec7b714` |
| Fetch date | 2026-11-24 |
| MIDI mode | section 2.3.2 "MIDI Mode" (pages 10-11): SHIFT plus Load Left and Load Right toggles MIDI mode, and the unit "will then transmit MIDI data like a normal MIDI controller". No message table, channel or note/CC numbers are given anywhere in the manual. |
| Native mode | section 2.3.1 "Native NHL Mode": the unit talks to Traktor over NI's proprietary NHL protocol, not MIDI. |
| USB name | section 5.1 "TRAKTOR KONTROL X1 Preferences" (page 45): the device shows as "TRAKTOR KONTROL X1 Mk2". |
| Support article | https://support.native-instruments.com/support/solutions/articles/69000880031-native-instruments-switching-your-controller-to-midi-mode (same SHIFT + both Load buttons switch; Controller Editor switches the unit to MIDI mode on launch) |

NI's Controller Editor manual describes how a user edits MIDI assignments; it publishes no fixed message list for
the X1 MK2 either. This matches the repo's earlier finding in
[2026-07-22-map-availability-survey.md](2026-07-22-map-availability-survey.md) ("Traktor Kontrol S2/S3/S4 MK3, X1
MK2, Z2: no static PDF; Controller Editor app; Mixxx").

The vendor PDF and its images are **not** committed to this repository (manufacturer copyright).

## Excluded sources

- Mixxx `Traktor Kontrol X1.midi.xml` (GPL-2.0-or-later). This repo is Apache 2.0, so the file may only cross-check a
  wire already taken from a vendor chart. With no vendor chart there is nothing to cross-check.
- `tools/deck-diagrams/devices/traktor-x1-mk2/midi.json`: its `footnotes.md` records it as a Mixxx ingest, so it is
  not a source of wires either.

## Hardware scope

Section 2.1 "Top Panel" (pages 8-9), callouts 1..19, per side unless noted: FX (Mode) button, FX (Dry/Wet) knob,
FX1/FX2/FX3 buttons and knobs, FX Assign buttons, Browse encoder (centre), Loop encoder, Load Left/Right and SHIFT
(centre), touch strip, HotCue buttons 1-4, Flux (Tap), Sync (Master), Cue and Play. Section 3.7 "Effects Section" says
each side is one Traktor effects unit.

The X1 MK2 has **no channel faders, no crossfader and no jog wheel** (the touch strip stands in for jog and scratch,
section 3.4.5). The issue's acceptance line asking for both channel faders and the crossfader cannot apply to this
device; a future live map binds play, cue, sync, the touch strip as jog, and the FX controls to the beat FX actions.

## What the follow-up replica PR does

Follow the S4 MK3 precedent (`apps/webui/frontend/src/lib/rb/midi/maps/traktor-s4-mk3.ts`):

- add `TRAKTOR_X1_MK2_MAP` (`vendor: 'Native Instruments'`, `nameMatch: 'Traktor Kontrol X1 MK2'`, `bindings: []`),
  registered `live: false` and kept out of `DEVICE_MAP_REGISTRY`, so no WebMIDI port and no engine export sees it
- add a practice fragment `apps/webui/frontend/src/lib/components/rb/practice/devices/traktor-x1-mk2.ts`
- add a measured `panel.json` and `panel.reference.json` under `tools/deck-diagrams/devices/traktor-x1-mk2/`, traced
  from the manual's section 2.1 top-panel figure, with every control `midi: null` and `shift_midi: null`
- add a test modelled on `apps/webui/frontend/tests/unit/practice-replica-traktor-s4-mk3.test.mjs`

The map cannot land before the panel: the "each entry has the registry shape" test in
`apps/webui/frontend/tests/unit/device-map-registry.test.mjs` refuses a non-live map that has neither hints nor a
committed panel. `tools/deck-diagrams/scripts/new_panel.py` reads wires from `device-maps.json`, so it cannot
scaffold a binding-free device; the panel is traced by hand, as the S4 MK3 panel was.

## Promotion rule

Should Native Instruments ever publish a MIDI message list for the X1 MK2, transcribe it into
`TRAKTOR_X1_MK2_MAP` as live bindings with `hardware_confirmed: false`, cite the list's URL and section in the map
header, and regenerate `apps/audio-engine/maps/device-maps.json` with
`node apps/webui/frontend/scripts/export-midi-maps.mjs`.
