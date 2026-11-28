# Mapping-file formats of rekordbox, Serato, Traktor and VirtualDJ (Mon 16 Nov 2026)

Spike for issue #10102 (epic #10036). Question: which of the four mapping formats most DJs
already own can Open DJ read into an installed map (`apps/webui/frontend/src/lib/rb/midi/`),
from public documentation alone, and what does each need from a user?

Clean room: every statement below describes structure and behaviour, with the public page it
comes from. No text, code or file from any vendor or community project is copied here, and no
sample file is committed. Pages were read on Mon 16 Nov 2026; the AlphaTheta help-centre
article named in the issue answered HTTP 403 to an unauthenticated fetch that day, so the
rekordbox section rests on the DJ TechTools write-ups and the AlphaTheta MIDI Learn guide
mirror listed under it, and should be re-read against the AlphaTheta page by the build issue.

Open DJ side: `MidiAction` in `apps/webui/frontend/src/lib/rb/midi/midi-types.ts` on main has
31 kinds today (the issue says 26; it has grown since Sun 8 Nov). The coverage table counts
against the 31.

## 1. rekordbox: MIDI window CSV

- **Container and encoding.** A plain CSV file written and read by the EXPORT and IMPORT
  buttons of rekordbox's MIDI settings window. One header row, one row per function.
- **Columns.** Name, function, type, then an input block with one cell per deck (deck 1 to 4),
  an output block with one cell per deck, then option and comment columns.
- **Message identity.** Each deck cell holds a hex code: the first nibble is the status kind
  (`9` Note On, `B` Control Change) and the next nibble the MIDI channel, followed by the
  note or CC number in hex (for example a `B0` code with number `22` is CC 34 on channel 1).
  The same function on another channel drives another deck: the deck is the column, not part
  of the function name.
- **Function naming.** A fixed vocabulary of rekordbox function names (one per row), with a
  type column saying how the control behaves (button, rotary, knob/slider, jog and so on).
- **LED output.** Yes: the output block holds the message rekordbox sends back per deck.
- **Modifiers and pad modes.** Shift is expressed as rows of their own; pad modes are rows
  per mode. Some functions (jog touch, jog scratch, jog pitch bend) are not mappable from the
  window and are hard-wired for Pioneer hardware, so a user export of a third-party
  controller has no usable jog rows.
- **Sources.** DJ TechTools, "Hack rekordbox: use any controller's jogwheels" (Mon 8 May
  2017), https://djtechtools.com/2017/05/08/hack-rekordbox-use-controllers-jogwheels/ ;
  DJ TechTools, "rekordbox 4.0.6 MIDI mapping arrives" (Wed 3 Feb 2016),
  https://djtechtools.com/2016/02/03/rekordbox-4-0-6-midi-mapping-arrives-performance-pack/ ;
  AlphaTheta, "How to customize rekordbox MIDI mapping",
  https://forums.pioneerdj.com/hc/en-us/articles/25240734758809-How-to-customize-rekordbox-MIDI-mapping
  (named by the issue; 403 on Mon 16 Nov 2026).

## 2. Serato DJ: `_Serato_/MIDI` XML presets

- **Container and encoding.** One XML file per preset in the user's `_Serato_/MIDI` folder,
  root element `midi` with an app-version attribute.
- **Message identity.** Each mapped control is a `control` element carrying the channel, the
  control type (Note On or CC), the event type and the decimal note or CC number.
- **Function naming.** The function is a child element named after a Serato action (platter
  move, platter touch, cue point and so on) with deck and slot attributes (deck 0 is deck 1).
  Value translation (`in_min` and `in_max`, data types such as relative binary offset for
  jogs) sits on the function element.
- **LED output.** Yes: output elements carry the off and on messages sent to light a button.
- **Modifiers and pad modes.** Yes: a modifier is a control of its own, and one physical
  control can carry several functions selected by `case` and `condition` elements that test
  modifier state. Pad modes are expressed through those conditions.
- **Sources.** DJ TechTools, "Hacking Serato DJ's MIDI mapping: jogwheels, touchstrips and
  modifiers" (Wed 11 Apr 2018),
  https://djtechtools.com/2018/04/11/hacking-serato-djs-midi-mapping-jogwheels-touchstrips-and-modifiers ;
  DJ TechTools, "Even more Serato DJ Pro MIDI hacking" (Mon 29 Oct 2018),
  https://djtechtools.com/2018/10/29/even-more-serato-dj-pro-midi-hacking-deleting-cue-points-tone-play-multiple-modifiers/ .
  Serato publishes no format specification; everything here is community-documented.

## 3. Traktor Pro: `.tsi`

- **Container and encoding.** An XML file whose `DeviceIO.Config.Controller` entry holds one
  Base64 string. Decoded, it is a tree of binary frames, each a four-character id and a
  big-endian 4-byte size, all values big-endian.
- **Message identity.** Each device has input and output definition lists (`DDCI`, `DDCO`) of
  `DCDT` records: a text name for the MIDI message (channel, kind and number spelled as a
  string such as channel 1, note C1) plus encoder mode and id. A mapping refers to a
  definition by integer id.
- **Function naming.** A mapping (`CMAI`) names its Traktor command by a numeric control id
  (the community keeps a command list on the wiki), with settings (`CMAD`): controller type,
  interaction mode, sensitivity, deck assignment.
- **LED output.** Yes: output mappings (mapping type Out) with controller and MIDI ranges,
  invert and blend flags.
- **Modifiers and pad modes.** Yes: two modifier conditions per mapping (id and value pairs);
  pad modes are modifier states.
- **Sources.** Ivan Zlatev and contributors, TraktorMappingFileFormat (MIT licence),
  https://github.com/ivanz/TraktorMappingFileFormat and its wiki pages "File Format
  Specification" and "Traktor Commands List",
  https://github.com/ivanz/TraktorMappingFileFormat/wiki/File-Format-Specification .
  The specification is reverse-engineered for Traktor Pro 2.x; newer Traktor versions may add
  frames it does not describe.

## 4. VirtualDJ: definition plus mapper XML

- **Container and encoding.** Two XML files. A controller **definition** (root `device`)
  gives a name to every MIDI code: `button`, `slider`, `encoder`, `jog`, `led`, `bar` and
  `color` elements with `channel` (VirtualDJ counts channels from 0), `note` (hex) or `cc`.
  A **mapper** (root `mapper`, with `device`, `author`, `version`, `date` and `priority`
  attributes) holds `map` elements pairing a definition key name (`value`) with a VDJScript
  `action`. Mappers live in `Documents/VirtualDJ/Mappers/`.
- **Message identity.** Only in the definition file. A mapper alone has key names and no
  MIDI numbers, so an importer needs both files.
- **Function naming.** A VDJScript expression, which can chain verbs and conditions; plain
  one-verb actions are translatable, scripts with conditions are not without an interpreter.
- **LED output.** Yes: `led` and `color` keys in the definition, driven from the mapper.
- **Modifiers and pad modes.** Shift is not in the definition; it lives in the mapper as
  VDJScript state. Pad modes are VDJScript too.
- **Sources.** VirtualDJ wiki, "Controller Definition" and "Controller Definition MIDI v8",
  https://virtualdj.com/wiki/ControllerDefinition.html ,
  https://virtualdj.com/wiki/ControllerDefinitionMIDIv8.html ; "Controller Mapping File v8",
  https://virtualdj.com/wiki/ControllerMappingFile_v8.html .

## 5. Licence and clean-room position

| Format | Owner of the format | Read a user-exported file at runtime | Commit a sample as fixture | Risk |
|---|---|---|---|---|
| rekordbox CSV | AlphaTheta | Yes: the user's own export of their own settings, read on their machine | Only one we write ourselves or one a user exports and gives under CC0; never a mapping file shipped by AlphaTheta or a controller vendor | Low: simple text, documented by the vendor's own export feature |
| Serato XML | Serato | Yes, same terms | Same rule; never a preset shipped with Serato or a vendor | Low to medium: no official spec, element vocabulary inferred |
| Traktor TSI | Native Instruments | Yes, same terms | Same rule; never a NI-shipped or vendor-shipped `.tsi` | Medium: reverse-engineered binary (the MIT documentation may be read; its code is not copied), version drift |
| VirtualDJ XML | Atomix (VirtualDJ) | Yes, same terms; both definition and mapper needed | Same rule; never a definition or mapper shipped with VirtualDJ | Medium: VDJScript actions need translating; definitions for built-in controllers ship inside the app |

## 6. Mapping coverage against the 31 `MidiAction` kinds

Estimates from the function vocabulary each source shows, not from parsing real files; the
build issue measures the real number on a sample.

| Format | Kinds expressible (estimate) | Gap |
|---|---|---|
| Serato XML | about 27 of 31 | Open DJ-specific kinds with no Serato verb: stem EQ toggle, key nudge, mixer deck-pair select, colour FX selection beyond filter |
| Traktor TSI | about 27 of 31 | Same Open DJ-specific kinds; command ids for stems differ by version |
| rekordbox CSV | about 24 of 31 | As above, plus jog rows for non-Pioneer gear (not mappable in the window) and mixer kinds that rekordbox leaves to hardware mixers |
| VirtualDJ XML | about 22 of 31 if only one-verb actions are translated | Every conditional VDJScript action (shift layers, pad modes) needs an interpreter; those rows become hints |

## 7. Recommendation, ranked

1. **Serato XML.** Plain XML with MIDI numbers, function, deck, value range, modifiers and LED
   output all in one file, and a large user base with exported presets. Highest coverage for
   the least parsing. Follow-on build issue: host-free once a CC0 sample exists; we can write
   our own sample from the documented structure for unit tests. Ids it would add: `CTRL-<PR>`.
2. **rekordbox CSV.** Simplest container and the vendor documents the export itself. Lower
   coverage (no third-party jog rows), but every rekordbox user can produce one in two clicks,
   which makes it the easiest to get a real sample of. Host-free with a self-written CSV;
   real accuracy needs one user export. Ids: `CTRL-<PR>`.
3. **Traktor TSI.** Full coverage on paper, but a binary decoder over a reverse-engineered
   spec with version drift. Build only after a user supplies a `.tsi` from a current Traktor
   for one named controller, so file it `needs-maintainer` (sample request). Ids: `CTRL-<PR>`.
4. **VirtualDJ XML.** Needs two files and a VDJScript subset translator; conditional scripts
   (where shift and pad modes live) do not translate. Build last, as a hint-producing importer
   rather than a full one. `needs-maintainer` for a user's definition plus mapper pair.

## 8. What a user would have to supply

| Format | Sample needed | Controller model needed | File the follow-on as |
|---|---|---|---|
| Serato XML | One exported preset, given under CC0 (optional: unit tests can use a self-written file) | Yes, to check accuracy on one device | host-free |
| rekordbox CSV | One CSV EXPORT, given under CC0 (optional for unit tests) | Yes | host-free |
| Traktor TSI | One `.tsi` from a current Traktor Pro, under CC0 | Yes, and the Traktor version | needs-maintainer |
| VirtualDJ XML | The definition and mapper pair for one controller, under CC0 | Yes, and the VirtualDJ build | needs-maintainer |
