# Rane ONE (`rane-one`): official MIDI source stop

Issue: [#11873](https://github.com/maintainer/music-dj-tools/issues/11873).
Recorded Sat 21 Nov 2026. This is the issue's permitted source-stop outcome: no
qualifying official Rane ONE MIDI message list or manual with wire-level MIDI
tables was located. This bounded search result is not proof that Rane has never
published one. No MIDI-backed diagram is delivered.

## Official sources investigated

The source investigation below was recorded by the scout and planner on Sat 21
Nov 2026. These observations are attributed rather than presented as fresh
builder downloads or inspections.

| Source | Observation and limit |
| --- | --- |
| [Rane ONE User Guide v1.5](https://cdn.inmusicbrands.com/rane/one/RANE-ONE-User-Guide-v1_5.pdf) | The scout downloaded and text-extracted the official guide. The planner independently checked the parsed text for MIDI references. The guide describes USB MIDI behavior but contains no note, CC or channel table. Neither inspection was a complete visual audit. |
| [Rane downloads](https://www.rane.com/downloads/) | The scout received a client-rendered shell without static document links. This limits discovery and does not establish that the full site has no downloads. |
| [Original ONE product page](https://www.rane.com/one.html) | The scout reported a live 404. Archived versions were reported to lead to the downloads page; the planner did not repeat that retrieval. |
| [ONE FAQ](https://support.rane.com/en/support/solutions/articles/69000814127-rane-dj-one-frequently-asked-questions) | The scout found no MIDI table. The planner independently saw setup, driver and Serato links, without a wire-level source. |
| [Archived Rane downloads page](https://web.archive.org/web/*/https://www.rane.com/downloads.html) | The scout's recorded archive check found the user guide and installers, without a MIDI-list document. Archive coverage is incomplete and is discovery evidence, not an exhaustive audit. |
| [Archived Rane ONE CDN enumeration](https://web.archive.org/cdx/search/cdx?url=cdn.inmusicbrands.com/rane/one/*&output=json&filter=statuscode:200&collapse=urlkey) | The scout's recorded enumeration found the user guide and installer files, without a MIDI-list document. Archive coverage is incomplete. |

The following third-party mirrors and related official Serato pages were also
recorded in the investigation. The mirrors are not qualifying Rane publications.

| Source | Observation and limit |
| --- | --- |
| [Rane ONE service manual mirror](https://www.manualslib.com/manual/2789279/Rane-One.html) | The scout inspected this third-party-hosted service manual and found no wire-level MIDI table. |
| [Rane ONE owner's manual mirror](https://www.manualslib.com/manual/2113506/Serato-Rane-One.html) | The scout inspected this third-party-hosted copy and found no MIDI appendix. |
| [Serato RANE ONE quickstart](https://support.serato.com/hc/en-us/articles/10173643861007-RANE-ONE-Quickstart-Guide) | The scout found no qualifying source, but full retrieval was blocked, so this was not fully inspected. |
| [Serato RANE ONE hardware page](https://serato.com/dj/hardware/rane-one) | The scout found no MIDI mapping file or implementation table; it links the quickstart guide. |

## Search and inspection provenance

The planner additionally searched `site:rane.com "ONE" "MIDI" "chart"` and
`site:cdn.inmusicbrands.com/rane/one/ MIDI`; no qualifying exact-model wire
table was located. Search results are discovery evidence, not an exhaustive
audit.

The scout recorded the official guide as 9,895,172 bytes and 56 pages, with
SHA-256 `3211b156eb826c07da8e89380de9296fc734ea76c5e43db577d2a9964c45a622`.
The scout used `pdftotext -layout` and reported eight MIDI mentions, all general
USB or source-selector notes, with zero note numbers, CC numbers or channel
tables. The planner independently opened the parsed PDF text and checked MIDI
references on Sat 21 Nov 2026. This remains text-inspection evidence, not a
page-by-page visual audit. The proprietary installers were not inspected.

## Unavailable implementation and validation

- MIDI wire identities, channel assignments, pad channels and SHIFT encoding
  are unavailable from a qualifying official source. No controls or SHIFT
  messages are inferred from community mappings, another Rane model, or the
  Rane ONE MKII.
- No `midi.json`, `layout.json`, `overlay.html`, `deck.html`, practice route or
  `source/plate-top.png` is generated for this outcome.
- Checksum: NOT RUN, because the required MIDI and layout inputs do not exist.
  Offline deck opening: NOT RUN, because no deck page is generated. Neither is
  claimed as passing.
- No jog-screen, LED-bitmap or HID protocol coverage is claimed.
- No vendor PDF, extracted text or full-page render is committed.

## Resuming construction

Obtain an official exact-model Rane ONE MIDI list or manual containing the
required wire-level tables, then resume deck-diagram skill steps 2 through 7.
The resumed work must validate the real MIDI map, documented SHIFT rows,
geometry, checksum and offline operation. This record does not waive any
figure or certify a completed deck.
