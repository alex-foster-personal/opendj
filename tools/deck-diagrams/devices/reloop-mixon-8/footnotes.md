# Reloop Mixon 8 Pro diagram footnotes

- Device id: `reloop-mixon-8`
- Issue: https://github.com/maintainer/music-dj-tools/issues/11870
- Checked: Saturday, 2026-11-21

## Source stop

No official Reloop Mixon 8 Pro control MIDI list or manual with physical-control
MIDI tables was located in the documented searches. This is a bounded source
result, not a claim that the product lacks MIDI or that Reloop could not publish
a map. The issue's permitted no-source outcome is recorded here so unsupported
MIDI numbers, channels, SHIFT encodings and geometry are not invented.

The official product page was rechecked on 2026-11-21. Its downloads list
firmware, a universal ASIO driver, a highlights overview, a Serato quick-start
guide, the instruction manual and product images. No control MIDI list appears
among the inspected downloads. This page observation is distinct from the
manual inspection and from the inherited issue reports.

| Official source | Reported result | Observation |
| --- | --- | --- |
| https://www.reloop.com/reloop-mixon-8-pro | HTTP 200, rechecked 2026-11-21 | Product downloads did not include a control MIDI list. |
| https://www.reloop.com/media/catalog/product/pdf/2/4/4/244789_Reloop_IM.pdf | HTTP 200, downloaded and inspected by the scout | The 44-page manual yielded no qualifying physical-control MIDI table. |
| https://www.reloop.com/media/custom/upload/Reloop-Mixon-8-Pro_Highlights-Overview.pdf | Inherited issue investigation | Feature overview; no qualifying wire table was identified. |
| https://www.reloop.com/faqs/mixon8pro.html | HTTP 200, rechecked 2026-11-21 | Functional SHIFT guidance is present, without physical-control MIDI identities. |
| https://serato.com/downloads/files/153491/Reloop+Mixon+8+Pro+Serato+DJ+Pro+Quick-Start+Guide.pdf | Unavailable in the scout check | The response was an HTML login or redirect page rather than a usable PDF; this is not evidence that the guide lacks a table. |

The scout reports that the official instruction manual was downloaded and
extracted on 2026-11-21. Its inherited SHA-256 is
`4f50f7735f0ef91b24aedfb9f2f5b29142a641690097eba08a224322165aa231`. A
word-boundary search found zero standalone occurrences of `MIDI`; inspection
also found no Control Change, Note On or Off, Program Change, velocity or SysEx
table. The manual documents functional SHIFT actions, but does not establish a
wire number, channel or CC or note value. The hash and extraction measurements
are attributed to the scout and were not recomputed for this record.

The following are candidate manufacturer endpoint probes, not links advertised
by Reloop. Each returned HTTP 404 in the scout check; a 404 concerns only that
guessed URL:

- https://www.reloop.com/media/custom/upload/Reloop-Mixon8_MIDI-Map.pdf
- https://www.reloop.com/media/custom/upload/Reloop-Mixon8Pro_MIDI-Map.pdf
- https://www.reloop.com/media/custom/upload/Reloop-Mixon-8-Pro_MIDI-Map.pdf
- https://www.reloop.com/media/custom/upload/Reloop-Mixon_8_MIDI-Map.pdf

The earlier issue comments record the attempted official URLs and the permitted
source-stop outcome: [the 2026-11-13 comment](https://github.com/maintainer/music-dj-tools/issues/11870#issuecomment-6840873818),
[the first 2026-11-21 source review](https://github.com/maintainer/music-dj-tools/issues/11870#issuecomment-7061626054),
and [the second 2026-11-21 source review](https://github.com/maintainer/music-dj-tools/issues/11870#issuecomment-7061866571).

Functional control labels, third-party mappings, MIDI-learn examples and other
Reloop models, including the Mixon 4, cannot establish Mixon 8 Pro wire
identities. No channel, note, CC, LED value, pad assignment or SHIFT encoding is
inferred from them.

## Deliberately absent

The following files are intentionally absent until an official exact-model
physical-control MIDI list or manual MIDI table is supplied:

- `midi.json`
- `layout.json`
- `overlay.html`
- `deck.html`
- `source/plate-top.png`

MIDI-source validation, SHIFT mapping and layer verification, plate comparison,
device checksum, hover checks and offline deck validation are `UNAVAILABLE`.
No placeholder map, geometry, HTML or image was created. The unblock condition
is an official exact-model physical-control MIDI list or manual MIDI table.
