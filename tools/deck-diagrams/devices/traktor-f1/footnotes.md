# Native Instruments Traktor Kontrol F1 diagram footnotes

- Device id: `traktor-f1`
- Issue: https://github.com/maintainer/music-dj-tools/issues/11919
- Checked: 2026-11-21

## Source stop

No official F1 MIDI list or manual containing the required physical-control-to-note/CC table was found in the checked sources. The checked documentation describes configurable assignments and the NHL-based User Map mode, but does not supply the wire identities needed by this diagram format. No MIDI numbers or geometry were inferred.

The HTTP observations and manual-reading details below are inherited from the issue investigation and handoff. This record's author did not repeat the vendor downloads. The support articles were also cited in the earlier issue comment.

| Official source | Inherited evidence and limitation |
| --- | --- |
| https://www.native-instruments.com/fileadmin/ni_media/downloads/manuals/traktor/traktor_kontrol_f1_manual_english.pdf | HTTP 200; version 2.11 (10/2016). Sections 4.12 and 5.1.4 describe MIDI mode and distinguish ordinary MIDI from the NHL-based User Map mode, without an F1 note/CC assignment table. |
| https://www.native-instruments.com/fileadmin/ni_media/downloads/manuals/Controller_Editor_Manual_English_2017_01.pdf | HTTP 200; version 2.2.0 (10/2017). Chapter 14 describes freely assignable F1 controls and assignment categories, without default note/CC values. |
| https://support.native-instruments.com/support/solutions/articles/69000880031-native-instruments-switching-your-controller-to-midi-mode | HTTP 200; documents the F1 SHIFT + BROWSE MIDI-mode action. Its concrete CC examples are for other NI controllers and do not establish F1 assignments. |
| https://support.native-instruments.com/support/solutions/articles/69000879868-native-instruments-what-is-controller-editor- | HTTP 200; describes Controller Editor customization without an F1 assignment table. |
| https://support.native-instruments.com/support/solutions/articles/69000879498-how-to-use-your-traktor-kontrol-device-as-a-midi-controller-with-ableton-live | HTTP 200; gives MIDI-mode guidance without the required F1 wire table. |
| https://www.native-instruments.com/en/products/traktor/dj-controllers/traktor-kontrol-f1/ | HTTP 429 inherited from the investigation; the product page was not used as evidence. |
| https://www.native-instruments.com/en/products/komplete/controller-editor/ | HTTP 429 inherited from the investigation; the product page was not used as evidence. |

The community and Mixxx material considered during the investigation is not an official source and is not used to populate this device. The Mixxx F1 preset is HID rather than a qualifying MIDI list, and user-created Controller Editor templates do not satisfy the issue's official-source requirement.

## Deliberately absent

There is no supported MIDI map, layout, plate image, overlay or offline deck for this device. MIDI-source validation, SHIFT verification, plate comparison, device checksum and offline deck validation are `UNAVAILABLE` until an official exact-model MIDI source is supplied. Diagram support remains pending.

`midi.json`, `layout.json`, `overlay.html`, `deck.html` and `source/plate-top.png` are intentionally absent. Vendor PDFs, text extractions and full-page renders are also intentionally absent from the repository.
