# Rane Four (`rane-four`): official MIDI source investigation

Issue: [#11907](https://github.com/maintainer/music-dj-tools/issues/11907).
Recorded Sat 21 Nov 2026. Outcome: the issue's permitted source stop.

No official FOUR MIDI list or manual with wire-level MIDI tables was located in
the documented investigation. This is a bounded search result, not proof that
such a document cannot exist. No MIDI-backed diagram is delivered.

## Official sources investigated

The earlier [repository investigation](../../../../docs/controller/research/RANE-FOUR-MIDI-Message-List.md)
records checks made Sun 8 Nov 2026. The issue planner checked the sources below
on Sat 21 Nov 2026 and inspected the newly located v1.3 guide. Earlier findings
and planner observations are attributed separately; they are not fresh builder
downloads or inspections.

| Official source | Observation and limit |
| --- | --- |
| [FOUR product page](https://www.rane.com/four/) | The planner's Sat 21 Nov retrieval exposed generic navigation and support links without a MIDI-table link. A generic page shell does not establish that no download exists. |
| [RANE downloads](https://www.rane.com/downloads/) | The planner's Sat 21 Nov retrieval likewise exposed a generic shell. The Sun 8 Nov investigation recorded drivers and firmware without a FOUR MIDI document. |
| [FOUR FAQ](https://support.rane.com/en/support/solutions/articles/69000828752-rane-four-frequently-asked-questions) | The planner's Sat 21 Nov FAQ check and official-domain searches did not locate a wire-level source. The earlier investigation recorded feature and setup information without a MIDI table. |
| [User Guide v1.0](https://cdn.inmusicbrands.com/rane/four/FOUR%20-%20User%20Guide%20-%20v1.0.pdf) | The Sun 8 Nov repository investigation found no wire-level table. Neither the planner nor the builder freshly downloaded this edition. |
| [User Guide v1.2](https://cdn.inmusicbrands.com/rane/four/FOUR%20-%20User%20Guide%20-%20v1.2.pdf) | The Sun 8 Nov repository investigation found no note/CC table. Neither the planner nor the builder freshly downloaded this edition. |
| [User Guide v1.3](https://cdn.inmusicbrands.com/Software/RD/FOUR%20-%20User%20Guide%20-%20v1.3.pdf) | Newly located and downloaded by the planner on Sat 21 Nov. Text inspection found general MIDI descriptions on PDF pages 10, 12 and 15, without channel/note/CC tables. See inspection limits below. |

The planner searched `site:rane.com FOUR MIDI message list implementation chart`
and `site:cdn.inmusicbrands.com rane FOUR MIDI pdf`. The builder repeated these
searches on Sat 21 Nov 2026; the returned guides and support articles supplied no
qualifying wire-level table. Search results are discovery evidence, not an
exhaustive inspection of all possible official publications.

## v1.3 inspection provenance and limits

The planner recorded the downloaded v1.3 document as 21,776,755 bytes and 39 pages,
with SHA-256:

```text
f15c6403b80c8eb676bd8aef6b6f8e9aae1450bfd9333bbea17eb1866ae725b7
```

The web PDF retrieval rejected the file because of its size; `curl` downloaded it
successfully. `pdftotext` was unavailable (exit 127). An isolated `uv` run using
`pypdf` extracted text and exited zero, with font-encoding warnings about missing
`fontTools`. This is text-inspection evidence, not visual inspection of every
page. The skill's Poppler extraction/render workflow was not completed. The
planner removed its temporary PDF after inspection; the builder relies on this
recorded provenance rather than claiming a repeated PDF inspection.

## Unavailable implementation and validation

- MIDI numbers, channel assignments, pad channels and SHIFT encoding remain
  unavailable from a qualifying official source. No SHIFT messages are inferred.
- The existing `panel.reference.json` records measured geometry only. Control
  figure labels and coordinates supply no MIDI wire identities; it is unchanged.
- No `midi.json`, `layout.json`, `overlay.html`, `deck.html`, `panel.json`, practice
  route or `source/plate-top.png` is generated for this outcome.
- Checksum: NOT RUN, because the required MIDI and layout inputs do not exist.
  Offline deck opening: NOT RUN, because no deck page is generated. Neither is
  claimed as passing; this uses the issue's explicit no-official-source outcome.
- No jog-screen, LED-bitmap or HID protocol coverage is claimed.
- Vendor PDFs, extracted text and full-page renders are not committed.

## Resuming construction

First locate an official exact-model FOUR MIDI list or official manual containing
the required wire-level tables, then follow the deck-diagram skill's source,
layout, SHIFT and offline-page checks. Community mappings, another model's
messages and generated stubs cannot substitute for the issue's vendor-document
criterion. A hardware capture may support separate future work, but does not
satisfy that criterion. This record documents the source stop; it does not waive
any figure or certify a completed diagram.
