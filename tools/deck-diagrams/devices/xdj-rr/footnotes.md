# XDJ-RR diagram notes

## Source and evidence

Derived from AlphaTheta's official
[XDJ-RR MIDI list, ver101](https://downloads.support.alphatheta.com/software_info/all-in-one-dj-systems/XDJ-RR/XDJ-RR_List_of_MIDI_Message_ver101_e.pdf),
retrieved Sat 21 Nov 2026. Local filename:
`XDJ-RR_List_of_MIDI_Message_ver101_e.pdf`.
SHA-256: `46d82ff4c6e8822d39fa91aca217d237065c0f39adcbc2f726ca5b1ca5b210ce`.

Page 1 supplies the numbered panel; pages 2-4 supply the wire tables.
The PDF, text extractions and full-page renders remain local and ignored.
`source/plate-top.png` is only the labeled panel, cropped from the page-1
150-dpi render at pixel rectangle (265, 205, 1390, 918), yielding 1125 x 713.
Poppler was unavailable during creation, so PyMuPDF rendered and extracted
all four pages instead. No MIDI identities were taken from another model.
This map is verified against the source, not confirmed with hardware.

## Channels and physical controls

| Category | One-based channels | Representation |
|:---|:---|:---|
| Deck controls and mode buttons | 1-4 | One representative row on 1; left target uses 1, right uses 2 |
| Performance pads | 6-9 | One representative row on 6; left target uses 6, right uses 7 |
| Browser | 1 | Global, shared with deck 1 |
| Mixer and effects | 5 | Separate explicit codes for each logical deck |
| DECK 1/2 and PC control mode | 1-4 | Representative row on 1, as specified in their table rows |
| LOAD illumination only | 12 | Output-only, omitted from input map |

Four logical deck channels do not imply four physical decks. Each of the
two physical sides has its own target and id, even when it shares a figure
number. The visible mixer strips join the explicit deck-1 and deck-2 rows;
the documented deck-3 and deck-4 codes remain in MIDI data.

## SHIFT, modes and multipart operations

- A yellow +SHIFT row specifies its own note or CC. It becomes a `shift`
  row with a `_shift` name, joined by `midi.shift_name` on the base target.
  The physical SHIFT buttons have no independent input row in this list;
  they are not assigned invented notes. The HTML toolbar exposes the layer.
- Each of the four physical pads per side has eight documented modes:
  hot cue, beat loop, slip loop, beat jump, and extension1-4. Pad data1 is
  `16 * mode_index + pad_index`, with zero-based indexes. SHIFT adds 8 to
  data1 on the same pad channel. The four mode-selection buttons use deck
  channels, notes 34-37; their SHIFT extension selectors use notes 38-41.
- Both platter and wheel-side rotation have speed and difference-count CC
  rows. The single jog target joins platter difference-count CC34 and its
  SHIFT CC41. Speed CC16/51, wheel CC48/54 and CC33/38, and touch notes
  32/72 remain distinct rows under figure 1-1.
- Tempo uses CC0 MSB plus CC32 LSB for 14-bit values 0-16383; the target
  joins the MSB. These are two parts, not two physical sliders.
- SYNC, LOOP IN and TIME MODE have long-press messages. These are `base`
  rows with `_long` names, not SHIFT twins. No other shifted deck-button
  messages are inferred from another controller's map.
- Browser rotation uses relative clockwise values 1-30 and counterclockwise
  values 127-98. Its press notes 51/97 share the rotary target with CC79/96.
- TRACK SEARCH and SEARCH each comprise two physical buttons under one
  figure. Each button has its own direction-specific target. BEAT LEFT
  and BEAT RIGHT likewise have separate targets under 2-1.
- EFFECT SELECT and CH SELECT each use several codes for one physical
  selector. The targets join ECHO and CH1 respectively; all other positions
  and their SHIFT variants stay in the MIDI rows. AUX SELECT similarly
  joins LINE, retaining OFF and PORTABLE rows.
- CROSS FADER ASSIGN is one CC95 with three data2 values, 0x00, 0x40 and
  0x7F. Its physical switch is on the front edge, not visible from above;
  page 1 shows only its printed 3-3 callout below the chassis. Its MIDI
  row is retained without an interactive target at that callout.
- DECK 1/2 (4-4) sends CC102 on the applicable logical deck channel. The
  source says SHIFT switches only the deck whose SHIFT is held; it does
  not give a separate SHIFT code. Its one visible target uses channel 1.

## Explicit omissions

WAIVE_FIG: 3-3

The official page-1 top-panel figure does not show the front-edge CROSS
FADER ASSIGN switch itself, only its 3-3 callout below the chassis. Page 3
documents its input CC95 on channel 5. Its row remains in `midi.json`, and
`layout.json` records the invisible switch in `out_of_scope` without a
top-panel target. A printed callout is not a physical control.

- Figures 3-11 through 3-14 (MIC LEVEL, MIC EQ HI, MIC EQ LOW and MIC
  SWITCH) have crossed-out wire columns. They are hardware-only and have
  no MIDI input targets or rows.
- Figure 3-16, CH LEVEL METER, has output CC2 on deck channels 1-4, not
  an input message. Its LED-level value table is output behavior. It is
  omitted from the input rows and interactive layout. The master meter
  and main display likewise have no input rows.
- The page-4 LOAD illumination rows are output notes 0-3 on channel 12,
  not input LOAD commands. Input LOAD is note 81 on deck channels 1-4.
- PC control mode CC100 and mixer mode CC101 have no numbered figure.
  Their UI paths (BROWSE > MIDI > LOAD and UTILITY > MIXER MODE) are
  retained as untagged system rows, without invented physical buttons.
- Source-selection keys, USB/record controls, screen keys and connectors
  without documented input rows remain inert in the image.

Of the 56 distinct input figures, 55 have 94 physical targets; figure
3-3 is the sole source-backed waiver above. All 184 input rows, including
shared-figure variants and the two system rows, remain available through
`midi.json`. The generated HTML uses
only local assets and the shared renderer's local interactions; it does
not send MIDI or control audio.
