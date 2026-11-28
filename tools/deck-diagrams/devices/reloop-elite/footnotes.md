# Reloop Elite diagram footnotes

- Device id: `reloop-elite`
- Issue: https://github.com/maintainer/music-dj-tools/issues/11909
- Checked: 2026-11-21

## Source stop

No official Reloop Elite control MIDI list or manual with physical-control MIDI
tables was located in the documented searches. This is a bounded source result,
not a claim that the product lacks MIDI or that Reloop could not publish a map.
The issue's permitted no-source outcome is recorded here so unsupported MIDI
numbers and geometry are not invented.

The product page and FAQ were rechecked on 2026-11-21. The product downloads
listed firmware, an ASIO driver, guides, an instruction manual and images, but
no control MIDI map. The FAQ described Serato hardware remapping without
publishing control message identities. These page observations are distinct
from the earlier manual inspection and from the scout's broader search.

The scout's 2026-11-21 checks reported the following official-source results:

| Official URL | Reported result | Observation |
| --- | --- | --- |
| https://www.reloop.com/reloop-elite | HTTP 200 | Product downloads did not include a control MIDI list. |
| https://www.reloop.com/faqs/elite.html | HTTP 200 | Serato remapping guidance; no control message table. |
| https://www.reloop.com/downloadfinder | HTTP 200 | No Elite option or qualifying direct map link found. |
| https://www.reloop.com/media/catalog/product/pdf/2/3/8/238128_Reloop_IM.pdf | Downloaded and inspected | English page 18 covers USB output-routing CC settings rather than physical-control or SHIFT messages. |

The earlier issue investigation reported a successful direct download and text
extraction of the 44-page instruction manual. Its inherited SHA-256 is
`663726c17c3b1f1edc3675ba7de75d9d44a649d07ab25d51ab4a31d1fa4d0ad2`; this hash
is preserved as prior evidence, not recalculated here. The manual's routing
utility table cannot support a physical-control diagram. The earlier report is
at https://github.com/maintainer/music-dj-tools/issues/11909#issuecomment-7060395952.
The 2026-11-13 STORM13 issue comment made the same distinction between routing
settings and a control map.

The scout also reported HTTP 404 for these manufacturer filename probes. A 404
establishes only that the individual candidate endpoint was absent:

- https://www.reloop.com/media/custom/upload/Reloop-Elite_MIDI-Map.pdf
- https://www.reloop.com/media/custom/upload/Reloop-Elite-MIDI-Map.pdf
- https://www.reloop.com/media/custom/upload/Reloop_Elite_MIDI-Map.pdf

The documented searches did not produce a qualifying exact-model manufacturer
source. Third-party mappings, MIDI-learn examples and other Reloop models are
not substitutes for the vendor source required by issue #11909.

## Deliberately absent

The following files are intentionally absent until an official exact-model
physical-control MIDI source is supplied:

- `midi.json`
- `layout.json`
- `overlay.html`
- `deck.html`
- `source/plate-top.png`

MIDI-source validation, SHIFT mapping and layer verification, plate comparison,
device checksum, hover checks and offline deck validation are `UNAVAILABLE`.
No placeholder map, geometry, HTML or image was created.
