# Rane Seventy-Two (`rane-seventy-two`): official MIDI source investigation

Issue: [#11876](https://github.com/maintainer/music-dj-tools/issues/11876).
Checked Sat 21 Nov 2026. Outcome: the issue's permitted source stop.

## Source stop

No official exact-model MIDI list or manual with wire-level MIDI tables was located in
the documented investigation. This is a bounded search result, not proof that such a
document cannot exist. No MIDI-backed diagram is delivered, and no MIDI numbers are
inferred from another model, a community map or hardware assumptions.

The earlier issue comment on Fri 13 Nov 2026 reported that the Rane downloads page was
client-rendered and that the support FAQs had no MIDI map. The source observations below
belong to the scout and planner checks on Sat 21 Nov 2026; they are not presented as a
new builder download.

## Official sources investigated

The scout reported these HTTP results and bounded observations:

| Official source | Result | Observation |
| --- | --- | --- |
| [Seventy-Two FAQ](https://support.rane.com/en/support/solutions/articles/69000814131-rane-dj-seventy-two-frequently-asked-questions) | 200 | No MIDI message list, chart or document link was located. MIDI appears in Serato mapping descriptions and setup prose. |
| [FAQ product link](https://www.rane.com/seventy-two-seventytwoxus) | 404 | Product URL linked by the vendor FAQ. |
| [Candidate product path](https://www.rane.com/products/seventy-two) | 404 | Candidate canonical product path. |
| [Legacy product path](https://dj.rane.com/products/seventy-two) | 301 | Redirects to the preceding product path. |
| [Rane Seventy-Two page](https://www.rane.com/seventy-two) | 200 | Client-rendered shell; no usable downloads section was exposed in the served HTML. |
| [Legacy user guide path](https://dj.rane.com/files/Seventy-Two-UserGuide-v1.1.pdf) | 301 then 404 | Redirects to a missing `www.rane.com` file. |
| [Seventy-Two User Guide v1.1](http://cdn.inmusicbrands.com/rane/seventy-two/Seventy-Two-UserGuide-v1.1.pdf) | 200 | Official 84-page guide. The scout's text extraction found no note/CC implementation table. |
| [User Guide filename variant](http://cdn.inmusicbrands.com/rane/seventy-two/Seventy-Two-User-Guide-v1.1.pdf) | 404 | Filename variant probe only. |
| [Seventy-Two Addendum v1.1](http://cdn.inmusicbrands.com/rane/seventy-two/Seventy-Two-Addendum-to-UserGuide-v1.1.pdf) | 200 | Firmware feature addendum. No qualifying wire-level MIDI table was located. |

The planner also opened the [HTTPS version of the successful guide](https://cdn.inmusicbrands.com/rane/seventy-two/Seventy-Two-UserGuide-v1.1.pdf)
and the [HTTPS version of the successful addendum](https://cdn.inmusicbrands.com/rane/seventy-two/Seventy-Two-Addendum-to-UserGuide-v1.1.pdf).
The planner observed 84 pages in the guide and eight pages in the addendum. The
planner's searches for an exact-model MIDI message list, implementation chart and MIDI
table returned operating documentation and related-model material, not a qualifying
source. The planner also found the [Seventy-Two firmware 1.6 release notes](https://cdn.inmusicbrands.com/rane/seventy-twoMKII/SEVENTY-TWO_Firmware_1.6_Release_Notes.pdf),
which describes features for SEVENTY-TWO and MKII but supplies no channel, note or CC
identities. A separate MKII guide cannot establish the original model's wire identities.

For context only, the scout noted that the older [Rane Sixty-Two manual](http://cdn.inmusicbrands.com/rane/pdf/sixtytwomanual250.pdf)
contains a MIDI Implementation appendix. That contrast does not provide a source for
the Seventy-Two.

## Inspection provenance and limits

The scout reported `pdftotext -layout` inspection of the official User Guide v1.1 and
Addendum v1.1. The reported guide size was 7,122,833 bytes, with SHA-256
`73db7324a70a81c3a6ad6cf4fd6f4d3e6e475419a2281e0d8cb73072c944d4a7`; the reported
addendum SHA-256 was
`4518bc5fdc3ef4ff12289d1c2e5fbd92d6c43274bd86c14d35aaafe86464633f`.
These hashes and the extraction results are retained as scout-reported provenance, not
as a fresh builder download. Vendor PDFs, extracted text and full-page renders remain
local only and are not committed.

The client-rendered Rane downloads interface could not be enumerated, so an unindexed
vendor document cannot be ruled out. The scout report is not an exhaustive visual review
of every page or language appendix. The documented investigation therefore says "not
located" rather than "does not exist".

## Deliberately absent

The following files are intentionally absent until a qualifying exact-model source is
available: `midi.json`, `layout.json`, `overlay.html`, `deck.html` and
`source/plate-top.png`.

- MIDI-source validation: UNAVAILABLE.
- SHIFT-layer validation: UNAVAILABLE. No SHIFT message rows are inferred.
- Geometry and plate comparison: UNAVAILABLE.
- Hover MIDI readout: UNAVAILABLE.
- Offline deck opening: NOT RUN.
- Device checksum: NOT RUN because `midi.json` and `layout.json` do not exist.

No jog-screen, LED-bitmap or HID protocol coverage is claimed. No `WAIVE_FIG:` lines
are used because there is no layout and no figure to waive.

## Resuming construction

First obtain an official exact-model MIDI list or official manual containing the required
wire-level tables. Then follow an internal file steps 2
through 7, including the vendor-source, SHIFT, geometry, offline-page and checksum gates.
Community mappings, another model's messages and generated stubs cannot substitute for
the issue's vendor-document criterion.
