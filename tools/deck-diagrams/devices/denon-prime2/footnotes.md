# Denon DJ PRIME 2 diagram footnotes

Device: `denon-prime2`. Tracking: [issue #11901](https://github.com/maintainer/music-dj-tools/issues/11901).
Source-check date: Sat 21 Nov 2026.

## Source stop

No qualifying official PRIME 2 MIDI table was found in these checked sources.
This records the issue's permitted source-unavailable outcome; it does not
deliver a controller diagram. General MIDI support does not establish channels,
note numbers, CC assignments or SHIFT encoding.

| Official source | Observation and provenance |
|:---|:---|
| [Denon DJ downloads](https://www.denondj.com/downloads) | Builder reopened the page. The PRIME 2 row lists Windows Driver v1.0.3, User Guide v5.3.0 and a firmware destination, but no MIDI specification. This agrees with the planner check. |
| [PRIME 2 User Guide v1.1](https://cdn.inmusicbrands.com/denondj/Prime2/PRIME_2-UserGuide-v1_1.pdf) | Planner reopened the 34-page exact-model guide and searched its extracted text for MIDI. Matches on printed pages 12 and 28 describe USB/computer-mode MIDI support without message assignments. Earlier issue checks report no MIDI table. Builder did not reopen this PDF. |
| [Combined Engine hardware User Guide v5.3.0](https://cdn.inmusicbrands.com/engine/53/PRIME%204%2C%20PRIME%204%2B%2C%20PRIME%202%2C%20PRIME%20GO%2C%20PRIME%20GO%2B%2C%20SC%20LIVE%204%2C%20SC%20LIVE%202%20-%20User%20Guide%20-%20v5.3.0.pdf) | The supplied issue comment dated Sat 21 Nov 2026 at 09:53:29 UTC reports inspection and no qualifying MIDI table. Inherited evidence, not independently reopened by this builder. |
| [Official PRIME 2 FAQ](https://support.denondj.com/en/support/solutions/articles/69000809599-denon-dj-prime-2-frequently-asked-questions) | Builder reopened the page and searched its extracted text for MIDI, with no match, agreeing with the planner check. Earlier issue checks report no MIDI message table. |
| [Engine DJ downloads](https://enginedj.com/downloads) | The supplied issue comment dated Sat 21 Nov 2026 at 09:53:29 UTC reports no qualifying table. Inherited evidence, not independently reopened by this builder. |

These are bounded source findings, not a claim that no table exists anywhere.
Text searches do not establish visual inspection of every manual page. No
assignments were inferred from other Denon models or third-party mappings.

## Implementation status

The following assets remain unimplemented:

- `midi.json`
- `layout.json`
- `overlay.html`
- `deck.html`
- `source/plate-top.png`

MIDI source validation, SHIFT mapping, figure checksum, plate matching and
offline deck verification are **UNAVAILABLE** pending a qualifying official
table. No vendor PDF, text extraction or full-page render is included. No
requirement is marked shipped and the catalog is unchanged.

## Resume condition

Locate or supply an official exact-model MIDI list or a manual containing MIDI
message tables. Then follow steps 2 through 7 of
[deck-diagram-recreate](../../../../.agents/skills/deck-diagram-recreate/SKILL.md),
using [DDJ-FLX10](../ddj-flx10/) as the reference shape. Keep vendor documents,
extractions and full-page renders local only. Transcribe actual assignments,
represent documented SHIFT rows, join one hit target per figure, compare the
overlay against the plate crop, pass the figure checksum and open the deck
offline before reporting a completed diagram.
