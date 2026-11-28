# Denon DJ LC6000 PRIME diagram notes

## Official sources and provenance

Retrieved Sat 21 Nov 2026 from the manufacturer's CDN:

- [MIDI specification v1.0](https://cdn.inmusicbrands.com/denondj/lc6000/LC6000-PRIME-MIDI-Specification-v1.0.pdf),
  local filename `source/LC6000-PRIME-MIDI-Specification-v1.0.pdf` (9 pages).
  SHA-256: `9fde4d92bc3fa604236678d9d72833dbf669383e7427f33d490c05f872962112`.
  Printed pages 2 and 3 supply the notes and single-byte CC inputs; page 4
  supplies the paired-byte CC inputs. Pages 5 onward describe feedback to the
  device, not additional input controls.
- [User guide v1.1](https://cdn.inmusicbrands.com/denondj/lc6000/LC6000-PRIME-User-Guide-v1.1.pdf),
  local filename `source/LC6000-PRIME-User-Guide-v1.1.pdf` (48 pages).
  SHA-256: `25a8c02bfc8b9b9825c154ce6d1f22dd5d4bf913260ab9ce447aa12eef2b972e`.
  Printed pages 4 through 6 identify the physical controls. `source/plate-top.png`
  is only the numbered top-panel drawing on printed page 4 (PDF index 3),
  rendered at 300 dpi. Its crop bounds in PDF points are
  `(302.4, 337.92, 543.36, 581.76)`, producing a 1004 by 1016 pixel PNG.
  No connection diagram, manual prose, header or footer is included.

The PDFs, text extractions and full-page renders remain ignored local working
files. The committed plate is the narrowly cropped interface drawing permitted
by the deck-diagram workflow. Extraction and rendering used PyMuPDF because
`pdftotext` and `pdftoppm` were unavailable. The inventory and notes are our own
derived data and explanation, not a copy of the manual.

## Wire conventions

- All 45 host-bound rows use human MIDI channel 1. The inventory contains 37
  notes and eight CC byte rows. Note controls send 127 on press or touch and 0
  on release. The specification associates these input rows with status 0x90;
  the inventory's `note` type does not invent a separate release address.
- Select and Auto Loop turns are relative CCs: reverse values run 127..64,
  forward values run 1..63, with increasing speed across each range. Their
  presses are separate notes on the same physical target.
- Jog rotation uses upper CC 55 and lower CC 54, each documented as relative
  with the same direction ranges. Platter Touch is a separate note 40.
- Pitch uses upper CC 8 and lower CC 40, each with absolute byte values 0..127.
  Needle Drop Touch is note 70. The needle scrub table prints CC 64 for BOTH
  upper and lower bytes, each with absolute values 0..127. Both source rows
  are retained separately by name. This unresolved source ambiguity is not
  corrected to an assumed CC pair and has not been hardware-verified.
- The layout selects turn rows for encoders and upper-byte rows for jog,
  pitch and needle scrub. Companion press, touch and lower-byte rows share
  the same local figure tag in `midi.json`; they are not extra hit targets.
- The physical Shift button sends note 26. The guide describes Shift functions,
  but the MIDI input tables document no separate +SHIFT addresses. Consequently
  all rows and the layout use the base layer, with no invented `shift_name`
  twins. The generated page's Shift toggle has no alternate wires to expose.
- Eight physical pads send notes 32..39. Hot Cue, Loop, Roll and Slicer have
  separate mode-selection buttons. The source does not supply different pad
  input addresses per mode, so the inventory does not manufacture mode rows.

## Local figure keys

Bracketed snake-case keys in MIDI row notes are our join keys, not vendor
figure numbers. They correspond to the guide's numbered callouts below.
One physical surface is one target even when it emits several input messages.

| Guide callout | Local figure key(s) | Physical target |
|:---|:---|:---|
| 1 | `needle_drop` | Strip, touch and scrub |
| 2 | `back` | Back |
| 3 | `forward` | Forward |
| 4 | `select` | Select / Zoom, press and turn |
| 5 | `jog` | Platter, touch and rotation |
| 6 | Out of scope | Platter display |
| 7 | Out of scope | Mechanical wheel resistance |
| 8 | `vinyl` | Vinyl |
| 9 | `play_pause` | Play / Pause |
| 10 | `cue` | Cue |
| 11 | `track_previous`, `track_next` | Track skip pair |
| 12 | `pitch` | Pitch fader |
| 13 | `pitch_minus`, `pitch_plus` | Pitch bend pair |
| 14 | `key_lock` | Key Lock / Reset |
| 15 | `sync` | Sync |
| 16 | `master` | Master |
| 17 | `shift` | Physical Shift button |
| 18 | `slip` | Slip |
| 19 | `censor` | Censor / Reverse |
| 20 | `pad_1`, `pad_2`, `pad_3`, `pad_4`, `pad_5`, `pad_6`, `pad_7`, `pad_8` | Eight pads, left to right |
| 21 | `hot_cue_mode` | Hot Cue mode |
| 22 | `loop_mode` | Loop mode |
| 23 | `roll_mode` | Roll mode |
| 24 | `slicer_mode` | Slicer mode |
| 25 | `parameter_back`, `parameter_forward` | Parameter pair |
| 26 | `loop_in`, `loop_out` | Loop boundary pair |
| 27 | `auto_loop` | Auto Loop, press and turn |
| 28 | `beat_jump_back`, `beat_jump_forward` | Beat jump pair |

There are 38 targets: 28 grouped callouts, minus the two non-input callouts,
plus five extra targets for button pairs and seven for the eight-pad bank.
No input figures are waived. The guide's black callout discs obscure parts
of some controls; hit boxes follow the physical control outlines, rather than
the discs. Geometry is measured in pixels on the crop, then stored as plate
percentages.

Rear connectors, display rendering and host-to-device illumination messages
are outside this input diagram. Display and mechanical controls have no dummy
MIDI rows. Both HTML pages are standalone local documentation: their hover,
press and value interactions do not send MIDI or control the app. Open
`deck.html` offline and use its link to inspect the red `overlay.html`.
