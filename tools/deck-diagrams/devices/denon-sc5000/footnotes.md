# Denon DJ SC5000 diagram footnotes

- Device id: `denon-sc5000`
- Issue: https://github.com/maintainer/music-dj-tools/issues/11905
- Checked: 2026-11-21

## Source stop

No official MIDI list or manual with MIDI tables was located for Denon DJ SC5000
in the documented searches. This is a source and access limitation, not a claim
that the product lacks MIDI or that no document can exist. The issue's permitted
no-source outcome is recorded here so unsupported MIDI numbers and geometry are
not invented.

The scout's checks on Sat 21 Nov 2026 reported the HTTP statuses and observations
below. The current guide was fetched successfully by the scout and its text was
inspected; this adds evidence to the earlier issue comment that had reported a
403 and left that guide unverified. These are attributed scout observations, not
fresh builder requests.

| Manufacturer URL | Scout-reported HTTP | Observation |
| --- | --- | --- |
| https://www.denondj.com/downloads.html | 200 | SC5000 and SC5000M entries list a driver and User Guide v5.3.0; no exact-model MIDI document was located. LC6000 has a separate MIDI specification. |
| https://www.denondj.com/downloads-archives.html | 200 | Archived SC5000 and SC5000M guides are listed; no MIDI document was located. |
| https://www.denondj.com/sc5000%20prime-sc5000primexus | 200 | Official product page without a qualifying MIDI download. |
| https://cdn.inmusicbrands.com/engine/53/SC6000%20PRIME%2C%20SC6000M%20PRIME%2C%20SC5000%20PRIME%2C%20SC5000M%20PRIME%20-%20User%20Guide%20-%20v5.3.0.pdf | 200 | Current combined guide, 66 pages; MIDI I/O prose, no wire table located. Scout SHA-256: `64a43588e33b727ca208883fdaf46f4dd19443a6ba71c39b4629260e9d2a0dd4`. |
| https://cdn.inmusicbrands.com/engine/4/docs/SC6000%20PRIME%2C%20SC6000M%20PRIME%2C%20SC5000%20PRIME%2C%20SC5000M%20PRIME%20-%20User%20Guide%20-%20v4.0.0.pdf | 200 | Combined guide, 62 pages; no MIDI wire table located. |
| https://cdn.inmusicbrands.com/denondj/SC5000/SC5000_Prime_User_Guide_v1.9.pdf | 200 | SC5000-only guide, 92 pages across five languages; MIDI I/O prose, no wire table located. Scout SHA-256: `deb1f40744167041087f2928cb6354e5e7605598aba34d039d6e487259b1ef1a`. |
| https://cdn.inmusicbrands.com/denondj/EngineOS/16/Engine%20v1.6%20User%20Guides/SC5000%20Prime%20-%20User%20Guide%20-%20v1.6.pdf | 200 | Older guide, 84 pages; no MIDI wire table located. |
| https://support.denondj.com/en/support/search/solutions?term=sc5000%20midi | Fetched; numeric status not recorded | No SC5000 MIDI message list or implementation document was located. |
| https://cdn.inmusicbrands.com/denondj/SC5000/SC5000_MIDI_Message_List.pdf | 404 | Candidate filename probe only. |
| https://cdn.inmusicbrands.com/denondj/SC5000/SC5000_PRIME_MIDI_Specification.pdf | 404 | Candidate filename probe only. |
| https://cdn.inmusicbrands.com/engine/53/SC5000_PRIME_MIDI_Message_List.pdf | 404 | Candidate filename probe only. |

The scout searched extracted guide text for `MIDI`, `CC`, `control change`,
`note on`, `note off`, `program change` and implementation-chart terminology.
Those were text searches, not a claim of visual inspection of every page. A 404
establishes only that the candidate endpoint was absent; it does not establish a
broader nonexistence conclusion.

The community map at
https://github.com/saustin2010/denon_sc5000_algoriddim_midi_mapping/blob/master/PRIME_MIDI_SPEC.md
was not used: the scout found LC6000 provenance plus SC5000M observations. It is
not an official SC5000 publication and cannot satisfy this issue's source
criterion. No channel, SHIFT, pad, LED or jog wire assignments are established
by this record.

## Deliberately absent

There is no supported MIDI map, layout, plate image, overlay or offline deck for
this device. `midi.json`, `layout.json`, `overlay.html`, `deck.html` and
`source/plate-top.png` are intentionally absent. MIDI-source validation,
SHIFT mapping and layer verification, plate comparison, device checksum, hover
checks and offline deck validation are `UNAVAILABLE` until an official
exact-model MIDI list or manual with wire tables is supplied. Empty or stub
assets would not satisfy the acceptance criteria and are not generated.

Construction can resume when that qualifying source is supplied. The future
build must then follow the deck-diagram skill steps 2 through 7, use the FLX10
shapes, use real vendor messages, include documented SHIFT rows, compare the
geometry, pass checksum, and validate the offline deck. This source stop does not
relax any acceptance criterion.
