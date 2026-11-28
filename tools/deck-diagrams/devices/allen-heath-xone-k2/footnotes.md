# Allen & Heath Xone:K2 diagram footnotes

## Source

- Allen & Heath XONE:K2 User Guide, publication AP8509 issue 3:
  https://www.allen-heath.com/content/uploads/2023/06/XoneK2_UG_AP8509_3.pdf
- MIDI Controls (page 9), MIDI Implementation Send (pages 14 to 16), Note table (page 19).
- PDF kept local only (manufacturer copyright). `source/plate-top.png` is a crop of the page 9 panel drawing.

## Channel

- Default MIDI channel 15; changeable in setup mode (page 11). All rows carry ch=15.

## Layers

- midi.json and layout.json hold the default (red) layer only.
- With latching layers on, the LAYER button cycles red, amber, green. The guide lists the amber and green
  numbers on pages 14 to 16 (for example top encoders CC22 to CC25 and CC44 to CC47); they are not
  modelled here. There is no SHIFT in the vendor map.
- Note numbers follow the guide's table: C-1 = 0, so C3 = 48, E3 = 52.

## Encoders

- Encoders send relative CC in two's complement; pushing sends a note (rows `*_push`, same fig).

## Out of scope

- LED return messages (MIDI Implementation Return, pages 17 to 18) and audio interface.
