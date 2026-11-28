# Pioneer DJ DJM-900NXS2 diagram footnotes

- Device id: `djm-900nxs2`
- Issue: https://github.com/maintainer/music-dj-tools/issues/11865
- Checked: 2026-11-21

## Source stop

The manufacturer support article identifies an exact-model `DJM-900NXS2
addendum MIDI Message EN` document, issued 09/Feb/2016 and listed as 295 kB.
The advertised download endpoint was not reachable. The Japanese support
article identifies a 307 kB Japanese twin, but that locale endpoint was denied
to the planner. The reachable Operating Instructions and Quick Start Guide
were inspected and do describe MIDI output, channel selection and button
behavior, but they do not contain the required control MIDI message table.

This is a source and access limitation, not a claim that the manufacturer
never published the addendum. The issue explicitly permits commenting the
attempted official sources and stopping when no official MIDI list or manual
with MIDI tables can be found. No MIDI numbers are transcribed from secondary
mirrors or substituted from another mixer model.

The scout reported the observations below on 2026-11-21. The planner
independently rechecked the exact English addendum endpoint and the Japanese
support article endpoint; those rechecks are marked in the observation text.

| Official URL | Observation |
| --- | --- |
| https://support.alphatheta.com/en/products/4416490599449 | Scout: HTTP 200 with a browser User-Agent; embedded metadata names the English MIDI Message addendum, 295 kB, issued 09/Feb/2016. |
| https://support.alphatheta.com/ja/products/4404624192665 | Scout: Japanese twin identified by article id 4404624192665 and reported as a 307 kB addendum. Planner recheck: HTTP 403. |
| https://downloads.support.alphatheta.com/manuals/DJM_900NXS2_DJM_900NXS2_MIDI_Message_e_v100_addendum/ | Scout: HTTP 404. Planner recheck: HTTP 404. This is the HTTPS form of the addendum href advertised by the vendor article. |
| https://downloads.support.alphatheta.com/manuals/DJM_900NXS2_DJM_900NXS2_MIDI_Message_e_v100_addendum.pdf | Scout: HTTP 404 candidate PDF form. |
| https://docs.pioneerdj.com/manuals/DJM_900NXS2_DJM_900NXS2_MIDI_Message_e_v100_addendum/ | Scout: HTTP 404 migrated-document endpoint. |
| https://downloads.support.alphatheta.com/manuals/dj-mixers/DJM-900/DJM-900NXS2_addendum_MIDI_Message_E.pdf | Scout: HTTP 404 candidate current-path filename. |
| https://downloads.support.alphatheta.com/midi-mapping/dj-mixers/DJM-900NXS2/DJM-900NXS2_MIDI_Message_List_E_10.pdf | Scout: HTTP 404 candidate MIDI-mapping path. |
| https://downloads.support.alphatheta.com/midi-mapping/dj-mixers/DJM-900/DJM-900NXS2_MIDI_Message_List_E_10.pdf | Scout: HTTP 404 candidate family path. |
| https://downloads.support.alphatheta.com/manuals/dj-mixers/DJM-900/DJM-900NXS2_DRI1300A_manual.pdf | Scout: downloaded Operating Instructions, 24 pages; no control MIDI table found. |
| https://downloads.support.alphatheta.com/manuals/dj-mixers/DJM-900/DJM-900NXS2_DRH1330C_quickstart_manual.pdf | Scout: downloaded Quick Start Guide, 16 pages; no control MIDI table found. |

The bounded searches also included:

- `"DJM-900NXS2_MIDI_Message_e_v100_addendum"`
- `site:alphatheta.com "DJM-900NXS2" "MIDI" addendum`

The earlier issue comments on 2026-11-13 and 2026-11-16 recorded a source
blocker. This attempt additionally identified the vendor-advertised addendum,
which is named but unreachable. Other manufacturer-language manuals, older
vendor path patterns and archive checks did not produce an accessible official
table. Those bounded search results do not prove that no publication exists.

## Deliberately absent

The diagram assets are intentionally absent until a qualifying official,
exact-model MIDI table is supplied:

- `midi.json`
- `layout.json`
- `overlay.html`
- `deck.html`
- `source/plate-top.png`

Source validation, fig checksum, SHIFT or layer mapping, plate comparison,
hover acceptance and offline deck opening are `UNAVAILABLE`. No synthetic
source, empty controls, blocked layout, fake geometry or waiver may
manufacture a pass.
