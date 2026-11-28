# Denon DJ SC6000 diagram footnotes

- Device id: `denon-sc6000`
- Issue: https://github.com/maintainer/music-dj-tools/issues/11869
- Checked: Sat 21 Nov 2026

## Source stop

No qualifying official Denon DJ MIDI list or manual with MIDI tables was
located for the SC6000 in the documented searches. This is a bounded source
and access limitation, not a claim that the player lacks MIDI or that no
document can exist. The issue's permitted no-source outcome is recorded here
so unsupported MIDI numbers and geometry are not invented.

The issue comment from Fri 13 Nov 2026 reported the following historical
searches. Its guide observations are retained as attributed issue evidence;
this builder did not download or inspect those documents.

| URL | Historical observation |
| --- | --- |
| https://cdn.inmusicbrands.com/engine/53/SC6000%20PRIME%2C%20SC6000M%20PRIME%2C%20SC5000%20PRIME%2C%20SC5000M%20PRIME%20-%20User%20Guide%20-%20v5.3.0.pdf | Shared guide, 66 pages; MIDI computer-mode prose, with no implementation tables reported. |
| https://cdn.inmusicbrands.com/denondj/SC6000/SC6000_PRIME_User_Guide_v1.7.pdf | Archived guide, 96 pages; no MIDI tables reported. |
| https://cdn.inmusicbrands.com/denondj/SC6000/SC6000_MIDI_Mapping.pdf | Reported 404. |
| https://cdn.inmusicbrands.com/denondj/SC6000/SC6000%20PRIME%20-%20MIDI%20Mapping.pdf | Reported 404. |
| https://cdn.inmusicbrands.com/denondj/SC6000/SC6000_PRIME_MIDI_Map.pdf | Reported 404. |
| https://www.denondj.com/sc6000-prime | Product page checked; no qualifying document reported. |
| https://www.denondj.com/downloads | Download index checked; no qualifying document reported. |
| https://community.enginedj.com/t/sc-players-midi-channels/28225 | Supplementary community discussion only; not a vendor MIDI implementation source. |

The lane scout's HEAD probes on Sat 21 Nov 2026 reported 404 for each
candidate endpoint below. These are candidate filename probes, not claims
that the documents were official publications or were downloaded.

| Candidate URL | Scout-reported HTTP |
| --- | --- |
| https://cdn.inmusicbrands.com/denondj/sc6000/SC6000-PRIME-MIDI-Specification-v1.0.pdf | 404 |
| https://cdn.inmusicbrands.com/denondj/SC6000/SC6000-PRIME-MIDI-Specification-v1.0.pdf | 404 |
| https://cdn.inmusicbrands.com/denondj/sc6000/SC6000_PRIME_MIDI_Specification_v1.0.pdf | 404 |
| https://cdn.inmusicbrands.com/denondj/sc6000/SC6000-MIDI-Specification-v1.0.pdf | 404 |
| https://cdn.inmusicbrands.com/denondj/SC6000Prime/SC6000-PRIME-MIDI-Specification-v1.0.pdf | 404 |
| https://cdn.inmusicbrands.com/denondj/prime-series/PRIME-SERIES-MIDI-Specification-v1.0.pdf | 404 |
| https://cdn.inmusicbrands.com/denondj/sc6000/SC6000_PRIME_MIDI_Message_List.pdf | 404 |

The scout separately probed these other-model endpoints, also reporting 404:

| Candidate URL | Scout-reported HTTP |
| --- | --- |
| https://cdn.inmusicbrands.com/denondj/sc6000m/SC6000M-PRIME-MIDI-Specification-v1.0.pdf | 404 |
| https://cdn.inmusicbrands.com/denondj/sc5000/SC5000-PRIME-MIDI-Specification-v1.0.pdf | 404 |
| https://cdn.inmusicbrands.com/denondj/prime4/PRIME4-PRIME-MIDI-Specification-v1.0.pdf | 404 |

Repository research also records the SC6000 as lacking an official document
and identifies the available Denon publication as the LC6000 specification,
not an SC6000 source:

- `docs/controller/research/2026-07-22-map-availability-survey.md:17-18`
- `docs/controller/research/2026-07-22-map-availability-survey.md:56`
- `(private path):61`
- `tools/deck-diagrams/scripts/ingest_mixxx.py:41` records no upstream Mixxx
  mapping for `denon-sc6000`.

No channel, note, CC, SHIFT encoding, pad, LED or jog assignment has been
established. General SHIFT descriptions or top-panel callouts do not establish
MIDI identities, and assignments from LC6000, SC6000M or SC5000 are not
borrowed.

## Deliberately absent

The following assets are intentionally absent: `midi.json`, `layout.json`,
`overlay.html`, `deck.html` and `source/plate-top.png`. MIDI-source validation,
SHIFT/layer validation, plate comparison, checksum, hover checks and offline
deck validation are `UNAVAILABLE` until a qualifying exact-model official
SC6000 MIDI list or manual with wire tables is supplied. Empty or stub inputs
would not satisfy the acceptance criteria and are not generated.

Once such an official source is available, construction can resume by following
deck-diagram skill steps 2 through 7, using the FLX10 schemas, transcribing
genuine vendor messages, implementing documented SHIFT rows, comparing
geometry against the plate, passing the checksum and opening the actual deck
offline. That future construction is not part of this source-stop change.
