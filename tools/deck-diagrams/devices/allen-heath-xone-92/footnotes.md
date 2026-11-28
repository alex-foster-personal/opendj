# Allen & Heath Xone:92

## Official source and plate

- Source: [Xone:92 User Guide AP5345 Issue 4](https://www.allen-heath.com/content/uploads/2023/06/Xone92-User-Guide-Issue-4.pdf), retrieved Sat 21 Nov 2026.
- The verified local archive has SHA-256 `ed280ba2d205b401a3e64b8bbf9c1b98c9315cf8491e8806276ee138d2107d35` and is `source/Xone92-User-Guide-Issue-4.pdf`. The vendor PDF, its text extraction and full-page renders remain ignored and uncommitted.
- Printed pages 28-30 provide the MIDI setup, control-code table and implementation chart. Page 38 provides the internal MIDI enable/channel switches and the VR4 Tempo/Data option.
- `source/plate-top.png` is a cropped official line drawing of the complete top control plate from printed page 6. It was rendered at 150 dpi and cropped to pixels `(145, 342, 1094, 1403)` with exclusive right and bottom edges, producing a 949 x 1061 image. The rear panel, rotary-fader alternatives and footer are excluded.

## Coverage and channel convention

The map covers the four documented CC controls: VCF 1 FREQ (CC12), VCF 2 FREQ (CC13), crossfader movement (CC92), and the internal-option Data Controller (CC94). CC94 is conditional: the TEMPO ADJ / DATA control must have its internal VR4 jumper moved from T (Tempo) to D (Data). The factory MIDI output channel is human channel 16; the internal CHANNEL switch changes it to channel 15. The four-way MIDI enable DIP defaults all ON. No hardware test was performed.

Bracketed snake_case tags in `midi.json` are our inventory identifiers, not vendor figure numbers. No figure waivers are needed.

## Layers and offline interaction

Only the base layer is documented. The manual has no SHIFT rows, so no hardware modifier is invented. The shared generator still provides its generic SHIFT button and keyboard handling; its click and keyboard nudge values are local illustration state, not measured hardware values, and do not establish any range for the undocumented CC94 configuration. The pages send no MIDI and control no audio.

## Outside this MIDI inventory

Analog channel gain/EQ/faders, cue and filter switches, aux sends, master/booth/headphone controls, filter resonance and other LFO controls, meter/indicator feedback, rear connectors and MIDI receive are visible on the plate but have no fabricated hit targets. FILTER 2 Tap Tempo's MIDI clock and START/STOP's documented transport messages are also out of scope because this layout schema encodes only note and CC identities. The MIDI list does not justify inventing note or CC rows for those real-time messages.
