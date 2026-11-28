# Native Instruments Traktor Kontrol S8 diagram footnotes

- Device id: `traktor-s8`
- Issue: https://github.com/maintainer/music-dj-tools/issues/11906
- Checked: Sat 2026-11-21

## Source stop

No qualifying official numeric MIDI note/CC table was located for the Native
Instruments Traktor Kontrol S8 in the documented checks. This is a source and
access limitation, not a claim that the product or every Native Instruments
document lacks MIDI information. The issue explicitly permits stopping when
the official MIDI list or manual with MIDI tables cannot be found, so no MIDI
numbers or geometry are invented here.

The scout's checks on Sat 2026-11-21 reported the manufacturer URLs and
observations below. The earlier issue comment on 2026-11-13 reached the same
source-stop conclusion. Those observations are attributed to the scout; this
record does not claim to have re-fetched the local PDF copies.

| Manufacturer URL | Scout-reported HTTP | Observation |
| --- | --- | --- |
| https://docs.native-instruments.com/pdf-guides/CONTROLLER_EDITOR_Manual_English.pdf | 200 | Controller Editor manual inspected; its S8 chapter describes assignable controls and MIDI operation but does not provide numeric note/CC rows. |
| https://docs.native-instruments.com/pdf-guides/Controller_Editor_Manual_English_2017_11.pdf | 200 | Alternate Controller Editor manual inspected; the S8 chapter at printed pages 207-222 does not provide a numeric MIDI table. |
| https://www.native-instruments.com/en/products/traktor/traktor-kontrol-s8/downloads/ | 429 | Official downloads page was unavailable to the scout; its contents were not treated as empty. |
| https://docs.native-instruments.com/pdf-guides/traktor_kontrol_s8_manual_english.pdf | 404 | Candidate manual filename only. |
| https://docs.native-instruments.com/pdf-guides/traktor_kontrol_s8_manual_japanese.pdf | 404 | Candidate manual filename only. |
| https://docs.native-instruments.com/pdf-guides/traktor_kontrol_s8_setup_guide_english.pdf | 404 | Candidate setup-guide filename only. |
| https://docs.native-instruments.com/pdf-guides/traktor_kontrol_s8_manual_german.pdf | 404 | Candidate manual filename only. |
| https://docs.native-instruments.com/pdf-guides/TRAKTOR_KONTROL_S8_Manual_English.pdf | 404 | Candidate filename probe only. |

The builder's bounded recheck on Sat 2026-11-21 used the following official
manufacturer-domain queries:

- `site:native-instruments.com "TRAKTOR KONTROL S8" MIDI`
- `site:docs.native-instruments.com "TRAKTOR KONTROL S8" MIDI`
- `site:docs.native-instruments.com "Controller Editor Template Documentation" S8`

The recheck located this exact-model official manual through the manufacturer
documentation index:

- https://docs.native-instruments.com/pdf-guides/TRAKTOR_KONTROL_S8_Manual_English_2014_10.pdf

Its indexed hardware reference explains that Controller Editor assigns MIDI
messages to S8 controls, while the manual does not print a numeric note/CC
map. The official support article below likewise describes switching the S8
into MIDI mode and customizing assignments, rather than supplying a fixed
factory table:

- https://support.native-instruments.com/support/solutions/articles/69000880031-native-instruments-switching-your-controller-to-midi-mode

The builder's recheck of the official downloads page through the web research
tool returned an inaccessible result without an HTTP status. It did not
establish whether that page links to another S8 MIDI table. The Controller
Editor manual refers to separate Template Documentation supplied with the
application; that possible source was not inspected because the application
is not installed here. No third-party mirror or mapping is used as a
substitute for an official numeric source.

The available official material establishes configurable MIDI behavior, not a
verified default S8 note/CC assignment. A functional control number in the
user manual is not a MIDI message number. SHIFT behavior is therefore also
not converted into a diagram layer without source-backed wire identities.

## Deliberately absent

`midi.json`, `layout.json`, `overlay.html`, `deck.html` and
`source/plate-top.png` are intentionally absent. MIDI-source validation, SHIFT
mapping, plate comparison, checksum, hover readout and offline-deck validation
are `UNAVAILABLE` pending an official exact-model numeric MIDI source.
