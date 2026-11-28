# Numark NS7III diagram footnotes

- Device id: `numark-ns7iii`
- Issue: https://github.com/maintainer/music-dj-tools/issues/11908
- Checked: 2026-11-21

## Source stop

No official MIDI list or manual with MIDI tables was located for Numark NS7III in
the documented searches. This is a source and access limitation, not a claim
about whether the product exists. The issue's permitted no-source outcome is
recorded here so unsupported MIDI numbers and geometry are not invented.

The scout's checks on 2026-11-21 reported the HTTP statuses and observations
below. The earlier issue comment on 2026-11-13 reported that the Numark user and
quickstart guides had also been checked without finding a MIDI message list.

| Manufacturer URL | Scout-reported HTTP | Observation |
| --- | --- | --- |
| https://www.numark.com/product/ns7iii | 200 | Official downloads checked; no MIDI list identified. |
| https://www.numark.com/images/product_downloads/NS7IIIUserGuide-v1.1.pdf | 200 | User Guide inspected; no note/CC table identified. |
| https://www.numark.com/images/product_downloads/NS7III-Quickstart-Guide-v1.1.pdf | 200 | Quickstart inspected; no MIDI table identified. |
| https://www.numark.com/downloads/ | 404 | Candidate endpoint only. |
| https://support.numark.com/en/support/search/solutions?term=ns7iii%20midi | 200 | Support search; no implementation document identified. |
| https://www.numark.com/search/search&keywords=NS7III%20MIDI | 404 | Candidate search endpoint only. |
| https://support.numark.com/en/support/solutions/articles/69000858019 | 200 | Display firmware recovery article, not a MIDI map. |
| https://www.numark.com/news/numark-unveils-flagship-ns7iii-controller | 200 | Product announcement, not a MIDI map. |
| https://www.numark.com/images/product_downloads/NS7III-MIDI-Message-List.pdf | 404 | Candidate filename probe only. |
| https://www.numark.com/images/product_downloads/NS7III_MIDI_Message_List_E1.pdf | 404 | Candidate filename probe only. |
| https://cdn.inmusicbrands.com/Numark/NS7III/NS7III_MIDI_Message_List.pdf | 404 | Candidate filename probe only. |

The documented search queries were:

- `site:numark.com NS7III MIDI message list`
- `site:support.numark.com NS7III MIDI implementation`

The User Guide's functional control numbers are not MIDI message numbers. It
does document SHIFT functions, but their wire encoding is unavailable. No
channel, LED, pad or jog assignments are inferred from third-party mappings,
older NS7 models or functional callout numbers.

## Deliberately absent

There is no supported MIDI map, layout, plate image, overlay or offline deck
for this device. `midi.json`, `layout.json`, `overlay.html`, `deck.html` and
`source/plate-top.png` are intentionally absent. MIDI-source validation, SHIFT
mapping and layer verification, plate comparison, device checksum, hover checks
and offline deck validation are `UNAVAILABLE` until an official exact-model
MIDI source is supplied.
