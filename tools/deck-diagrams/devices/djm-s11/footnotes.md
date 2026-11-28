# DJM-S11 diagram notes

## Provenance

Derived from the [official AlphaTheta MIDI list](https://downloads.support.alphatheta.com/midi-mapping/dj-mixers/DJM-S11/DJM-S11_MIDI_Message_v100_E.pdf),
`DJM-S11_MIDI_Message_v100_E.pdf`, retrieved Sat 21 Nov 2026. SHA-256:
`e0b2b8eefd96b71756119639e3e3a8871aff7a7e319c7de141d2ba6ca63ab8f6`.
All nine pages were inspected. The PDF, extracted text and full-page renders
remain local and ignored. Poppler was unavailable on the build host, so
PyMuPDF supplied the text extraction and 150 dpi renders instead.
`source/plate-top.png` is the page-one pixel crop (375, 210, 1338, 2258),
963 by 2048 pixels, containing the top and front panels without page furniture.
Layout coordinates are percentages of that crop; control extents were measured
against the plate and their centres surveyed from the printed callouts.

## Fig and message conventions

Vendor ids are lowercased and hyphens become underscores: D1-1 becomes
`d1_1`, G-21 becomes `g_21`, M7 becomes `m7`. Every message has one normalized
fig tag and a one-based PDF page reference. Shared fig rows are expanded per
physical control. Input rows include documented feedback addresses in their
notes; feedback is not represented as a second user input. No MIDI values are
inferred for controls absent from the table.

There are 386 input rows: 79 mixer, 74 effect, 127 deck and 106 touchscreen
messages. They cover 166 distinct figs: 91 physical targets and 75 explicitly
waived virtual screen targets. This is a publication transcription, not a
hardware capture, and does not send MIDI or connect to the app.

## Channels and encoding

- Status `9n`/`Bn` gives deck channels 1 through 4. Physical shared-side rows
  resolve to channels 1/2; loop/parameter and fader-start rows explicitly
  mentioning four decks retain channels 3/4 on their respective side too.
- FX statuses 94/95 use channels 5/6; 96/B6 use global channel 7.
- Physical pads use channels 8/9, as printed on page 5. Their SHIFT messages
  stay on the same channel and add eight to Data1. The touchscreen hot cues
  explicitly use channels 10/11. No undocumented physical pad modes or
  channel variants are invented.
- Mode-button double presses literally print channel 14, and SHIFT double
  presses channel 12, for the shared left/right rows. These values are
  preserved for both figs. The channel-assignment heading repeats DECK1/2
  for channels 14/15; the map does not guess a correction or invent 13/15
  variants for these rows.
- Both MSB and LSB CC addresses are retained for each 14-bit control. The
  physical target joins its MSB. Touchscreen sliders are single 7-bit CCs.
- `base` shows the normal physical operation (BEAT FX for LEVEL/DEPTH,
  LOOP OPTION on for 4BEAT LOOP). `shift` holds its genuine modifier twin.
  `mode` retains alternate conditions, and `shift_mode` retains conditions
  requiring SHIFT, including fader-start transitions and double presses.
  The first available twin of each layer is joined in the layout. Every
  additional channel, encoder push, simultaneous message and condition
  remains in the expected map; the generic reference renderer does not
  simulate FX selection, deck assignment, double presses or screen changes.
- SHIFT changes labels/highlights and the hover readout names the joined
  twins. The displayed primary channel/code remains the base address. This
  offline teaching diagram is not a MIDI transmitter or practice replica.
- The publication gives generic pad addresses only. Mode buttons and their
  shifted/double-press messages are separate controls; no per-pad-mode
  wire table or generic renderer pad-mode selector is claimed.

## Publication discrepancies

Hex status and Data1 take precedence over decimal/channel/pitch annotations:

- Page 2, crossfader max-edge HOT CUE1 start: channel column says 1 but
  status is 91. The map retains channel 2 and records the printed channel.
- Page 4, LEVEL/DEPTH under BEAT FX prints decimal 2/34 but hex 0A/2A;
  FX1_1 prints decimal 4/36 but hex 02/22. Both hex pairs are retained.
- Page 4, BROWSE and base BACK print channel 7 but use Bn/9n. Side-based
  n=0/1 resolves channels 1/2, matching the deck convention. SHIFT BACK
  explicitly uses 96 and therefore remains global channel 7.
- Page 4, SHIFT SMOOTH ECHO FX rows print channel 7 but use 94/95. The map
  retains channels 5/6. Each selected-FX condition lists two input messages;
  both are retained. These messages document press value 127 only.
- Page 6, G-9 NEEDLE SEARCH DECK1 prints channel 2 but status B0: channel 1
  is retained. G-10 uses B1 and channel 2.
- Page 7, G-43 CH FADER prints NOTE but status B2/B3. The map retains CC
  66 on channels 3/4. Pitch spellings do not override numeric hex data.
- Page-one callouts truncate D1-12, D1-15, D1-20, D2-13 and D2-14. Their
  targets use the full ids from the page-five table and physical row order.
- G-11/G-12 alias G26; both documented deck-move addresses are retained
  for each gesture instead of guessing a direction from the plate. G-27
  aliases G-21, including SHIFT, and G-32 aliases G-23.

## Scope boundaries

M1-1/M1-2 input selectors are shown on the plate but absent from the MIDI
input tables. M17 MIC LEVEL and M22 CROSSFADER FEELING ADJUST are explicitly
hardware controls. None receives a fabricated MIDI row or hit target. Meters,
sockets and screen artwork are not represented as input messages.

The touchscreen has real MIDI controls, not HID-only controls. Its 75 figs
belong to alternate waveform/deck/touch-MIDI views on pages 6 through 9,
not fixed top-panel control positions. Their full wire rows remain in
`midi.json`, with individual geometry exclusions below and in `layout.json`.
WAIVE_FIG: g_1
Virtual touchscreen target, PDF p6; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_2
Virtual touchscreen target, PDF p6; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_3
Virtual touchscreen target, PDF p6; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_4
Virtual touchscreen target, PDF p6; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_5
Virtual touchscreen target, PDF p6; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_6
Virtual touchscreen target, PDF p6; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_7
Virtual touchscreen target, PDF p6; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_8
Virtual touchscreen target, PDF p6; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_9
Virtual touchscreen target, PDF p6; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_10
Virtual touchscreen target, PDF p6; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_11
Virtual touchscreen target, PDF p6; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_12
Virtual touchscreen target, PDF p6; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_21
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_22
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_23
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_24
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_25
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_26
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_27
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_28
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_29
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_30
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_31
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_32
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_33
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_34
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_35
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_36
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_37
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_38
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_39
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_40
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_41
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_42
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_43
Virtual touchscreen target, PDF p7; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_50
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_51
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_52
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_53
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_54
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_55
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_56
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_57
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_58
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_59
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_60
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_61
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_62
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_63
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_64
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_65
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_66
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_67
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_68
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_69
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_70
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_71
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_72
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_73
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_74
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_75
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_76
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_77
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_78
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_79
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_80
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_81
Virtual touchscreen target, PDF p8; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_82
Virtual touchscreen target, PDF p9; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_83
Virtual touchscreen target, PDF p9; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_84
Virtual touchscreen target, PDF p9; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_86
Virtual touchscreen target, PDF p9; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_87
Virtual touchscreen target, PDF p9; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_89
Virtual touchscreen target, PDF p9; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_90
Virtual touchscreen target, PDF p9; alternate screen geometry is outside this physical-plate reference.

WAIVE_FIG: g_92
Virtual touchscreen target, PDF p9; alternate screen geometry is outside this physical-plate reference.
