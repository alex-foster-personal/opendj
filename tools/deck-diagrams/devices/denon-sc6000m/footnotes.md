# Denon DJ SC6000M diagram footnotes

- Device id: `denon-sc6000m`
- Issue: https://github.com/maintainer/music-dj-tools/issues/11902
- Checked: 2026-11-21

## Source stop

No official MIDI list or manual with MIDI tables was located for Denon DJ
SC6000M in the documented searches. This is a source and access limitation,
not a claim about whether the product exists. The issue's permitted no-source
outcome is recorded here so unsupported MIDI numbers and geometry are not
invented.

The scout's checks on 2026-11-21 reported the HTTP statuses and observations
below. The earlier issue comment on 2026-11-13 reported that Denon's product
and support sites had also been checked without finding a MIDI document.

| Manufacturer URL | Scout-reported HTTP | Observation |
| --- | --- | --- |
| https://www.denondj.com/downloads | 200 | Current document index; the SC6000M PRIME entry offers User Guide v5.3.0, but no MIDI list was located. |
| https://www.denondj.com/downloads-archives.html | 200 | Legacy index; the SC6000M PRIME entry offers guides v1.5, v1.6 and v1.7, but no MIDI list was located. |
| https://www.denondj.com/sc6000m-prime | 200 | Official product page; no MIDI document was located in the served content. |
| https://www.denondj.com/sc6000m | 404 | Candidate short product path only. |
| https://support.denondj.com/en/support/search/solutions?term=SC6000M%20MIDI | 200 | Search returned compatibility and LC6000 material, not an SC6000M MIDI implementation. |
| https://support.denondj.com/en/support/solutions | 200 | Help centre reachable; no qualifying source was located through the documented search. |
| https://cdn.inmusicbrands.com/denondj/SC6000M/SC6000M_PRIME_User_Guide_v1.7.pdf | 200 | Archived 96-page guide inspected; Computer Mode is mentioned, but no note or CC tables were identified. |
| https://cdn.inmusicbrands.com/engine/53/SC6000%20PRIME%2C%20SC6000M%20PRIME%2C%20SC5000%20PRIME%2C%20SC5000M%20PRIME%20-%20User%20Guide%20-%20v5.3.0.pdf | 200 | Current 66-page shared guide inspected; no MIDI implementation tables were identified. |
| https://cdn.inmusicbrands.com/denondj/lc6000/LC6000-PRIME-MIDI-Specification-v1.0.pdf | 200 | A real MIDI specification, but it is for LC6000 PRIME and is not an SC6000M source. |
| https://cdn.inmusicbrands.com/denondj/lc6000/LC6000_MIDI_Specification_v1.0.pdf | 404 | Candidate LC6000 filename probe only. |
| https://cdn.inmusicbrands.com/denondj/LC6000/LC6000_MIDI_Specification_v1.0.pdf | 404 | Candidate LC6000 filename and case probe only. |

The archived guide's top-panel drawing has functional callouts, not MIDI
figure or message identities. It documents SHIFT functions without their wire
encoding, so no channel, note, CC, pad or jog assignment is inferred. The
issue's conditional SHIFT-row criterion gives no basis for making up a layer
when no map is built.

### Supplementary community check

The scout also checked the [Mixxx controller directory](https://github.com/mixxxdj/mixxx/tree/main/res/controllers)
on 2026-11-21 through its GitHub contents API request. It supplied no SC6000
or SC6000M mapping. This is supplementary community evidence, not a
manufacturer source and not a basis for MIDI assignments.

## Deliberately absent

There is no supported MIDI map, layout, plate image, overlay or offline deck
for this device. `midi.json`, `layout.json`, `overlay.html`, `deck.html` and
`source/plate-top.png` are intentionally absent. MIDI-source validation,
SHIFT/layer verification, plate comparison, device checksum, hover checks and
offline deck validation are `UNAVAILABLE` until an official exact-model MIDI
source is supplied. No placeholder inputs or alternative practice replica are
created.
