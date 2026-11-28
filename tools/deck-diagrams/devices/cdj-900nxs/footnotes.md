# CDJ-900NXS expected MIDI map and diagram

Manual-derived input map, not a hardware-tested capture or an app MIDI map.

## Source and crop

- Official [English operating manual DRI1168](https://downloads.support.alphatheta.com/manuals/CDJ_900NXS_DRI1168_manual.pdf), retrieved Sat 21 Nov 2026.
- Local archive: `source/CDJ_900NXS_DRI1168_manual.pdf`.
- SHA-256: `a64b78d8fa781a15126ea13d095e87deef61d962f4a2828f38dc6d0766704aed`.
- Printed page 36 (PDF index 35) supplies all 38 input rows: five CCs and 33 notes.
- Printed pages 14-15 identify the physical controls. Page 14 (PDF index 13) supplies the plate.
- `source/plate-top.png` is a 554 x 694 pixel crop of the actual panel drawing,
  rendered at scale 2 from PDF rectangle (135, 111, 412, 458) points. It excludes
  prose, page furniture and enlarged duplicate inset drawings. Peripheral callout
  labels are outside the crop; the crosswalk below retains their identities.
- The PDF, extracted text and full-page renders are local-only ignored working
  sources. Only the requested panel crop and derived assets are committed.

## Channels, values and layers

The player supports MIDI channels 1-16 through its utility setting. This diagram
uses channel 1 explicitly for every message. Substitute the configured channel
when connecting hardware. The status nibble `n` is zero-based: channel 1 sends
`B0` for CC and `90` for note-on. Switch data is 127 on press and 0 on release,
using the same note-on status. There is no separately asserted note-off wire.

CC addresses and data values are distinct. Jog-touch rotation is CC 0x10,
tempo is CC 0x1D, touch/release is CC 0x1E, jog-ring rotation is CC 0x30 and
browser rotation is CC 0x4F. Decimal addresses are stored in JSON.

Jog CC values are centered at 64. Touch rotation spans 0.06X-4X on either
side; ring rotation spans 0.5X-4X, with 64 below 0.49X. Forward speeds occupy
65-127, reverse speeds 63-0. Tempo increases from 0 at minus to 127 at plus;
touch/release increases left to right. Encoder increments use 1-30 clockwise
and 127-98 counterclockwise, saturating at 30 steps per message.

The source has no SHIFT message variants. `layers` contains only `base`, and
all `shift_name` values are null. The shared page generator includes a software
SHIFT toolbar and keyboard modifier; neither asserts a hardware SHIFT control
or changes any wire for this player. Dial values on the page are local teaching
interactions only; the page does not connect to MIDI hardware or play audio.

## Physical join crosswalk

Bracketed snake_case tags in `midi.json` are our semantic join keys, not vendor
fig codes. Original manual text labels run 1-9, a-z, A-H; the page rasterizer
renders these as sequential numbers 1-43. Both are shown below where different.
Search and call pairs, and each beat-divide button, receive separate targets.
The large jog target uses rotation as primary; its ring CC and touch note are
retained as additional rows. The encoder uses rotation as primary and retains
its push note. There are 35 targets for 38 rows, with no checksum waivers.

| Fig key | Manual callout / rendered number | MIDI message (hex address) |
| --- | --- | --- |
| `jog_wheel` | G / 42 | jog_touch_rotate: CC 0x10; jog_ring: CC 0x30; jog_touch: NOTE 0x20 |
| `tempo_slider` | F / 41 | tempo_slider: CC 0x1D |
| `touch_release` | w / 32 | touch_release: CC 0x1E |
| `browse_encoder` | t / 29 | browse_rotate: CC 0x4F; browse_push: NOTE 0x33 |
| `play_pause` | 1 | play_pause: NOTE 0x00 |
| `cue` | 2 | cue: NOTE 0x01 |
| `search_fwd` | 3 | search_fwd: NOTE 0x02 |
| `search_rev` | 3 | search_rev: NOTE 0x03 |
| `track_search_next` | 4 | track_search_next: NOTE 0x04 |
| `track_search_prev` | 4 | track_search_prev: NOTE 0x05 |
| `loop_in` | 8 | loop_in: NOTE 0x06 |
| `loop_out` | 9 | loop_out: NOTE 0x07 |
| `reloop_exit` | a / 10 | reloop_exit: NOTE 0x08 |
| `quantize` | g / 16 | quantize: NOTE 0x09 |
| `memory` | z / 35 | memory: NOTE 0x0A |
| `call_next` | x / 33 | call_next: NOTE 0x0B |
| `call_prev` | x / 33 | call_prev: NOTE 0x0C |
| `delete` | y / 34 | delete: NOTE 0x0D |
| `time_auto_cue` | h / 17 | time_auto_cue: NOTE 0x0E |
| `tempo_range` | D / 39 | tempo_range: NOTE 0x10 |
| `master_tempo` | E / 40 | master_tempo: NOTE 0x11 |
| `jog_mode` | A / 36 | jog_mode: NOTE 0x12 |
| `master` | B / 37 | master: NOTE 0x1E |
| `sync` | C / 38 | sync: NOTE 0x1F |
| `reverse` | 5 | reverse: NOTE 0x21 |
| `beat_divide_3_4` | c / 12 | beat_divide_3_4: NOTE 0x23 |
| `beat_divide_1_3` | c / 12 | beat_divide_1_3: NOTE 0x24 |
| `beat_divide_1_2` | c / 12 | beat_divide_1_2: NOTE 0x25 |
| `beat_divide_1_4` | c / 12 | beat_divide_1_4: NOTE 0x26 |
| `beat_divide_1_8` | c / 12 | beat_divide_1_8: NOTE 0x27 |
| `four_beat_loop` | 7 | four_beat_loop: NOTE 0x2A |
| `slip` | 6 | slip: NOTE 0x2C |
| `eject` | v / 31 | eject: NOTE 0x2F |
| `tag_track` | s / 28 | tag_track: NOTE 0x30 |
| `back` | r / 27 | back: NOTE 0x32 |

## Out of scope

- USB STOP (d / 13), media selectors DISC/USB/LINK/rekordbox (i-l / 18-21): no input addresses in the MIDI table.
- BROWSE, TAG LIST, INFO/LINK INFO, MENU/UTILITY (n-q / 23-26): no input addresses in the MIDI table.
- Main display (m / 22), jog display (H / 43), USB and STANDBY indicators (e / 14, u / 30), SLIP LOOP indicator (b / 11): visual outputs, not documented MIDI inputs.
- USB insertion slot (f / 15), rear/front connectors, disc slot and power switch: outside the documented top-panel MIDI input scope.
- HID, screen pixels and illumination output: no asserted mappings; this is a manual-derived MIDI input diagram, not a hardware capture.

No addresses are inferred for the visible unwired controls. Setup buttons can
select USB-MIDI control mode as described on page 36 without themselves being
listed MIDI inputs. Displays, indicator lamps and HID are not missing input figs.
