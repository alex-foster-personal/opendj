# Hercules DJControl Inmix diagram footnotes

- Device id: `hercules-djcontrol-inmix`
- Issue: https://github.com/maintainer/music-dj-tools/issues/11942
- Checked: 2026-11-21

## Source stop

No official MIDI list or manual with MIDI tables was located for the exact
catalog model in the documented manufacturer searches. This is a source and
access limitation, not a claim about whether the product exists. The issue's
permitted no-source outcome is recorded here so unsupported MIDI numbers and
geometry are not invented.

The HTTP observations below are inherited from the issue comment posted at
2026-11-21T06:57:07Z. This record's author did not repeat those requests.

| Manufacturer URL | Reported HTTP status |
| --- | --- |
| https://support.hercules.com/en/product/djcontrolinmix-en/ | 403 |
| https://support.hercules.com/en/product/djcontrol-inmix-en/ | 403 |
| https://support.hercules.com/en/?s=inmix | 403 |
| https://www.hercules.com/en-us/search/?q=inmix | 403 |
| https://ts.hercules.com/download/sound/manuals/DJC_Inmix/DJC_Inmix_MIDI_Mapping.pdf | 404 |
| https://ts.hercules.com/download/sound/manuals/DJC_Inmix/DJCInmix_MIDI_Commands.pdf | 404 |
| https://ts.hercules.com/download/sound/MIDI_Mapping/DJ_Inmix/DJControl_Inmix_MIDI_Command_List.pdf | 404 |
| https://ts.hercules.com/download/sound/manuals/DJC_Inmix/User_Manuals/DJControl_Inmix_user_manual_EN.pdf | 404 |

The documented manufacturer-domain search queries were:

- `site:hercules.com "DJControl Inmix"`
- `site:ts.hercules.com Inmix MIDI`
- `Hercules "DJControl Inmix" manual MIDI`

The earlier issue report on 2026-11-12 tried the same manufacturer support and
download URL family. Results for DJControl MIX and Inpulse are different models
and are not used as substitutes. No third-party mapping is used here.

## Deliberately absent

There is no supported MIDI map, layout, plate image, overlay or offline deck
for this device. MIDI-source validation, SHIFT verification, plate comparison,
device checksum and offline deck validation are `UNAVAILABLE` until an official
exact-model MIDI source is supplied or the issue owner corrects the target
model. `midi.json`, `layout.json`, `overlay.html`, `deck.html` and
`source/plate-top.png` are intentionally absent.
