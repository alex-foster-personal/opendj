# DDJ-1000SRT diagram notes

This is an offline MIDI reference diagram. It does not install an app MIDI map,
connect hardware, or implement a practice replica. Dial values illustrate the
existing diagram interaction only; they do not send MIDI.

## Evidence

Derived from AlphaTheta's official [DDJ-1000SRT MIDI message list](https://downloads.support.alphatheta.com/firmwares/dj-controllers/DDJ-1000SRT/DDJ-1000SRT_MIDI_Message_List_E1.pdf),
retrieved Sat 21 Nov 2026. Original filename:
`DDJ-1000SRT_MIDI_Message_List_E1.pdf`.

SHA-256: `677eae60319d9fa3237b93694b603677aba210e08c11cc4a6a565379ce6a58ee`.

The local archive is `source/DDJ-1000SRT_MIDI_Message_List_E1.pdf`.
The PDF, text extractions and full-page renders are ignored working evidence;
none is distributed. Only the tightly cropped labeled interface plate is kept.
The crop is page 1, PDF points `(44,94)-(542,340)`, rendered at 3 pixels per point
to `source/plate-top.png` (1494 by 738). It excludes the rear plate and tables.

| PDF page | Derived information |
|:---------|:--------------------|
| 1 | Top/rear callouts, channel assignment, browser addresses |
| 2 | Deck inputs and mixer through M15 |
| 3 | M16-M20 and sound color / beat effects |
| 4 | Pads 1-3 in all eight modes |
| 5 | Pads 4-6 in all eight modes |
| 6 | Pads 7-8, mode selectors and both parameter buttons |

Every map row records its page, direction, layer, normalized FIG and hexadecimal
status/data byte. `code` is decimal. This is a transcription of wire facts with
original interpretation notes, rather than a copy of the manual's prose.

## Channels and repeated hardware

| Human channel | Use |
|:--------------|:----|
| 1-4 | Deck 1-4 controls, channel mixer strips and pad mode/parameter buttons |
| 5 | Beat effects F6-F11 |
| 6 | Unused |
| 7 | Browser, global mixer and sound color FX, including all four F1 pairs |
| 8-11 | Performance pads for decks 1-4 respectively, including SHIFT |

Channels are one-based: note status `90` is channel 1, `97` is channel 8;
CC status `B6` is channel 7. Grouped rows retain one representative channel
(deck 1 or pad deck 1) and enumerate the actual channels in `channels`. Fixed
global messages never inherit that expansion. F1 has four distinct CC pairs
on channel 7, not one common CC on channels 1-4.

D6 is an exception: both left deck-select conditions print wire status `92`
and both right conditions print `93`, data byte `72`. The assign-reference
channel column differs between conditions; the map follows the transmitted
status bytes, hence channels 3 and 4. There is no documented SHIFT twin for D6.

Suffix families normalize to one checksum FIG: B1-L/R to B1, D6-L/R to D6,
M2-M7/M11/M17 channel suffixes to their parent, M16-1/2 to M16, and F1-1/2/3/4
to F1. All distinct input addresses remain in the map. Spatial targets depict
the left deck, the left browser, channel 1 (second mixer strip from the left),
and the global controls. The right deck and other strips are not duplicate
targets. B1's primary is rotation, while deck-conditional load presses remain
separate named rows. M11, M17, M18, F8 and F9 select one representative position
for hover; all other positions and documented switch-release messages remain
in `midi.json`.

## SHIFT, modes and values

D18 is hardware SHIFT, note 63 on the deck's channel. D19 is GRID ADJ/SLIDE,
notes 13 and 15. Explicit `base` and `shift` row layers distinguish modifiers.
`midi.shift_name` joins a documented alternate message at each applicable
target. Click the toolbar SHIFT button, or hold the keyboard Shift key, to
highlight alternate names. Releasing Shift restores the base labels.

Pads keep the same channel under SHIFT. For pad index `i` (zero-based), the
base note is `16 * mode_index + i` and its SHIFT note is eight higher. The
eight ordered modes are HOT CUE, ROLL, SLICER, SAMPLER, CUE LOOP, SAVED LOOP,
SLICER LOOP and PITCH PLAY. All 128 representative pad input addresses are
recorded. The PAD MODE selector changes the hover readout for the eight pads;
mode-dependent PARAMETER button rows stay in the map, with HOT CUE as their
spatial primary. Mode selectors also retain LONG messages.

Continuous controls with MSB/LSB entries retain both CC numbers. Combine the
two 7-bit values as `(MSB << 7) | LSB`; the layout points to the MSB. TEMPO has
a distinct SHIFT pair, CC 5/37 instead of 0/32. Browser rotation uses relative
CW values 1-30 and CCW values 127-98. Jog rotation uses values starting at 65
clockwise and 63 counterclockwise; platter Vinyl On/Off, GRID, SHIFT, ring and
touch messages are separate rows, not one invented encoder address.

M2's displayed SHIFT twin is the PLAY fader-start message (note 102). The
conditional SYNC (81) and CUE (82) messages are also recorded. Although the
vendor groups M1 and M2 in that block, its notes limit those messages to
channel-fader start. The crossfader target therefore has no asserted SHIFT
message. Switch positions include their note-on and the other positions'
note-off messages; a row's `data2` records 127 or 0 for those transitions.

## Feedback and exclusions

The PDF has no additional output-only FIGs. Where its output column repeats
an input address, that is feedback, not an extra input control. Pad output
velocity selects an LED color; it is not an input velocity-sensitive playing
contract. The diagram does not implement LED color rendering, jog display
bitmaps, meters, local illumination or HID. MIC1/MIC2 level and mechanical
JOG ADJUST have no input rows in this MIDI list, so no addresses are invented.

WAIVE_FIG: M16
Page 1 locates LINE/PHONO switches on the rear panel; page 3 specifies note 70
on channels 3/4. Their real messages are retained, but the top-only crop has
no matching physical target.

## Rebuild and check

From the repository root:

```sh
uv run --locked python tools/deck-diagrams/scripts/generate_html.py tools/deck-diagrams/devices/ddj-1000srt
uv run --locked python tools/deck-diagrams/scripts/checksum.py tools/deck-diagrams/devices/ddj-1000srt
uv run --locked python tools/deck-diagrams/scripts/verify_hover_ac.py tools/deck-diagrams/devices/ddj-1000srt
```

Open `deck.html` or `overlay.html` directly from disk. Both use the relative
plate image and embedded scripts/styles; neither requires a daemon or network.
