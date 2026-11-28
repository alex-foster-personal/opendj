# Native Instruments Traktor Kontrol S3 (`traktor-s3`) diagram footnotes

- Exact model: Native Instruments Traktor Kontrol S3
- Device id: `traktor-s3`
- Issue: https://github.com/maintainer/music-dj-tools/issues/11868
- Checked: Sat 21 Nov 2026

## Permitted source stop

This is the issue's permitted source-stop outcome. No qualifying official
exact-model numeric MIDI assignment table was located in the bounded source
investigation. This does not prove that no such document exists anywhere. The
S3 supports a MIDI mode, but the sources below do not establish note, CC or
channel identities for its physical controls. No MIDI numbers or geometry are
inferred.

## Official Native Instruments sources

The observations below preserve their source and inspection limits. The issue
investigation and the earlier Codex source check supplied the inherited results;
the scout supplied the manual measurements. This builder did not re-download
vendor material.

| Source | Observation and limit |
| --- | --- |
| [Official S3 manual](https://docs.native-instruments.com/pdf-guides/traktor/TRAKTOR_KONTROL_S3_MK1_Manual_English_0120.pdf) | The scout downloaded and text-extracted the 39-page manual. The planner independently searched the parsed text for MIDI, assignment and Control Change, with no matches. This was text inspection, not a complete visual audit, and no wire-level table was located. |
| [S3 MIDI-mode instructions](https://support.native-instruments.com/support/solutions/articles/69000879411-traktor-switching-your-kontrol-s3-to-midi-mode) | The scout and planner read this article. It documents entering and leaving MIDI mode and firmware prerequisites, but provides no note, CC or channel assignments. |
| [General NI MIDI-mode article](https://support.native-instruments.com/support/solutions/articles/69000880031-native-instruments-switching-your-controller-to-midi-mode) | The scout reported HTTP 200 and the planner saw search-result content. It discusses MIDI-mode switching and does not provide an S3 numeric assignment table. Generic Controller Editor examples for other devices do not establish S3 assignments. |
| [S3 product and downloads page](https://www.native-instruments.com/en/products/traktor/dj-controllers/traktor-kontrol-s3/?tab=downloads) | The scout recorded HTTP 429 and could not inspect this page. That is an access limitation, not evidence that the page contains no table. An earlier issue investigation checked a different S3 product URL and reported a redirect. |
| [Old S3 manual URL](https://www.native-instruments.com/fileadmin/ni_media/downloads/manuals/traktor/TRAKTOR_KONTROL_S3_Manual_English.pdf) | The issue investigation recorded HTTP 404. |
| [Alternate old S3 manual URL](https://www.native-instruments.com/fileadmin/ni_media/downloads/manuals/traktor/Traktor_Kontrol_S3_Manual_English_0118.pdf) | The issue investigation recorded HTTP 404. |
| [Older old S3 manual URL](https://www.native-instruments.com/fileadmin/ni_media/downloads/manuals/TRAKTOR_KONTROL_S3_Manual_English_0817.pdf) | The 2026-11-13 issue investigation recorded HTTP 404. |
| [Older Traktor-path S3 manual URL](https://www.native-instruments.com/fileadmin/ni_media/downloads/manuals/traktor/TRAKTOR_KONTROL_S3_Manual_English_0817.pdf) | The 2026-11-13 issue investigation recorded HTTP 404. |
| [Traktor Pro MIDI configuration](https://docs.native-instruments.com/ni-tech-manuals/traktor-pro-manual/en/configuring-midi-controller-for-controlling-traktor) | The scout recorded HTTP 403 and did not inspect the page. No exact-model assignment was established. |

The issue comments from 13 Nov 2026 and 21 Nov 2026 record earlier source
attempts and findings: [13 Nov investigation](https://github.com/maintainer/music-dj-tools/issues/11868#issuecomment-6840510023)
and the 21 Nov source-stop recheck posted at 11:07 UTC. Those comments are
historical evidence, not fresh downloads by this builder.

## Manual provenance and inspection limit

The scout recorded the official manual as 6,649,559 bytes and 39 pages, with
SHA-256
`ddc9919116c1d89b13510069a9f228dc929fe851df9e19fc7fdb2622c3d6bfc2`.
Its `pdftotext -layout` extraction was 61,834 bytes and had zero
case-insensitive `MIDI` matches, alongside positive extraction controls for
`TRAKTOR` and `Crossfader`. These are attributed measurements from the scout,
not a page-by-page visual audit by this builder. No installed Traktor mapping,
installer, hardware capture, or full visual manual audit was performed.

## Third-party mirror

[Adorama's manual mirror](https://www.adorama.com/col/productManuals/NI26660.pdf)
is not a Native Instruments host. The 13 Nov issue investigation recorded it as
a 39-page copy with no occurrence of `MIDI`; that inherited observation was not
re-fetched by this builder and is not treated as a qualifying vendor source.

Community mappings, another NI model, and the absence of a configured Mixxx
`traktor-s3` MIDI preset are not substitutes for the issue's vendor-provenance
criterion. They are not used to populate this device.

## Deliberately absent

The following requested assets are intentionally absent because their MIDI
inputs are unavailable:

- `midi.json`
- `layout.json`
- `overlay.html`
- `deck.html`
- `source/plate-top.png`

MIDI channels, pad messages, SHIFT encoding, HID protocol and LED behavior are
not inferred or claimed. No SHIFT layer is claimed because no qualifying source
documents the required wire rows.

## Validation status

- Checksum: NOT RUN / UNAVAILABLE because `midi.json` and `layout.json` do not exist.
- Hover validation: NOT RUN / UNAVAILABLE because `layout.json` and `deck.html` do not exist.
- Offline deck opening: NOT RUN / UNAVAILABLE because no deck page was generated.
- No vendor PDF, text extraction or full-page render is committed.

## Resuming construction

Obtain an official exact-model MIDI list or a vendor manual containing numeric
wire assignments, then resume deck-diagram skill steps 2 through 7. The resumed
work must validate the real MIDI map, any documented SHIFT rows, real plate
geometry, checksum and offline operation. This record does not waive any
acceptance check or certify a completed controller diagram.
