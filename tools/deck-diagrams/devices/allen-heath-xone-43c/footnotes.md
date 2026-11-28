# Allen & Heath Xone:43C

## Official source and plate

- Source: [Xone:43C User Guide AP9967 issue 2](https://www.allen-heath.com/content/uploads/2023/07/AP9967_2_X43C_UG.pdf), retrieved Sat 21 Nov 2026.
- Local archive: `source/AP9967_2_X43C_UG.pdf`. The PDF, `source/manual.txt` and full-page `source/midi-list-page-*.png` renders remain ignored and uncommitted.
- Printed page 21 specifies 18 MIDI controls and channel setup; pages 22-23 give the parameter tables. These tables, rather than the note-name conversion chart on page 24, supply every address here.
- `source/plate-top.png` is the front/top-panel drawing from printed page 25 (zero-based PDF page 24), rendered at 150 dpi with PyMuPDF. Poppler was unavailable on the build host. Crop bounds are left 202, top 688, right 1018, bottom 1600 pixels, with exclusive right/bottom edges. The resulting 816 x 912 PNG excludes the rear panel, page heading and footer.
- This is a cropped official line drawing, not a photograph. Percentage target coordinates use this crop. Channel strips run 1, 2, 3, 4 from left to right.

## Coverage and channel convention

All 18 documented controls have one target each: four channel faders and 14 buttons (Mic CUE/ON, four channel CUEs, four channel FILTERs, X:FX, HPF, BPF and LPF). Bracketed snake_case tags in `midi.json` are our inventory identifiers, not manufacturer figure numbers. No figure waivers are needed.

`ch: 16` is the factory-default human channel. The manual's hex `0F` is the zero-based wire-channel nibble, not human channel 15. The channel is configurable and saved by the hardware. Hold Mic/Aux CUE at power-on, use HPF/LPF to select the channel, then press the flashing Mic/Aux CUE to exit (page 21). This expected map records the default, without claiming that a particular unit still uses it.

Faders send `Bn xx 00-7F` (values 0-127). Buttons use the note numbers on page 23 and note-on velocity `7F` (127). The manual disagrees about off messages: the generic description on page 22 gives `9n xx 00`, while every individual button row on page 23 gives `8n xx 00`. Both are recorded without claiming a hardware-observed resolution. `type: "note"` identifies the physical note, so off messages do not create duplicate targets.

## Layers and offline interaction

Only the base layer is documented. There are no vendor SHIFT rows, pad modes or modifier twins. The shared HTML generator includes a generic SHIFT toggle and keyboard handler; neither exposes alternate MIDI addresses on this device. Keyboard Shift also reverses the diagram's fader nudge. These are local diagram interactions, not hardware features.

Open `deck.html` or `overlay.html` directly from disk. They use the relative plate PNG and inline CSS/JavaScript, with no network dependency. Hover shows the expected address; buttons show pressed feedback and faders can be nudged. This inventory is transcribed from official documentation, not hardware-confirmed, and neither page sends MIDI or controls audio.

## Outside this MIDI inventory

Visible controls without published MIDI addresses stay on the reference plate without interactive targets: input selectors, gain/trim and EQ, X:FX dry/wet knobs, crossfader and its assignment/curve switches, filter resonance/frequency, master/booth levels, and headphone split-cue/mix/level controls. No numbers are inferred for them.

Meters, indicators, USB audio routing, connectors and controls on external X:LINK-connected devices are outside this inventory. The manual says the mixer can receive MIDI, but this diagram does not infer LED feedback behavior from that statement.
