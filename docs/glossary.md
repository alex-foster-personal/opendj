# Glossary

Terms used across this repo that a newcomer cannot reasonably google. Rekordbox internals in
particular are undocumented by Pioneer; most of what follows was established by reading bytes
and correlating against known-good audio, and several entries record a wrong first guess that
cost real time.

Cross-references in **bold**. Ranked jargon gaps and cross-file clashes:
an internal file (harvest via `scripts/terminology_scan.py`).

## Rekordbox file and database internals

**ANLZ**
Rekordbox's per-track analysis files, written alongside the audio (`.DAT`, `.EXT`, `.2EX`).
They hold the beat grid, waveform previews, and vocal-intensity data. This project reads them
with `pyrekordbox` and caches parsed results in an internal directory. ANLZ is the source
of truth for anything grid- or waveform-shaped; the database is not.

**PQTZ**
The beat-grid section inside an **ANLZ** file. Each row carries a beat number (1 to 4, where 1
is the downbeat) and a timestamp. Everything in the rig that snaps to a beat (**Quantize**,
**Beat Sync**, loops, cue seeks) resolves against real PQTZ rows. The build never interpolates
or invents grid points; a track with no PQTZ fails loudly rather than getting a synthetic grid.

**PSSI**
Rekordbox's phrase-structure tag inside **ANLZ**: beat-indexed section entries plus a track-level
mood. `/anlz` maps it to the `phrases` lane when present; full distinction and traps:
an internal file.

**PVDI**
The vocal-intensity section inside a `.2EX` file, driving the blue vocal bars in the browser.
Written by **rekordbox 7+ analysis only** (Apr 2024 onward), so its presence tracks *analyzer
version, not vocal content*: a track can be full of vocals and have no PVDI simply because it
was analysed by an older rekordbox. Present on roughly 39 percent of this library. The
remaining 61 percent render as an honest `not_analyzed` state, and can optionally be filled by
**demucs**/**RoFormer** separation into the **vocal-cache**. Always probe the file, never a
database flag.

**PWV6 / PWV7 / PWV4 / PWAV**
Waveform preview sections inside **ANLZ**, in descending order of fidelity. PWV6/PWV7 are
tri-band (used for the coloured waveform); PWV4 and PWAV are mono fallbacks. The fallback
chain is PWV6 -> PWV4 -> PWAV -> null, and null renders as an explicit dash, never a fake
waveform.

Two traps, both established the hard way:
- The 3-byte band order is **byte0 = low, byte1 = mid, byte2 = high**, scale 0..127. An
  earlier mid/high/low reading was wrong and was disproven by correlating against ffmpeg band
  envelopes.
- Normalize by the per-track `preview_max`, **never by 127**. Real values top out near 87, so
  dividing by 127 renders everything too dark.

`pyrekordbox`'s PWV6 `tag.get()` raises `KeyError: 0`, so `rb_vendor.py` walks the raw PMAI
sections itself.

**PMAI**
The container/section header format inside **ANLZ** files. Relevant because the raw section
walker in `rb_vendor.py` parses it directly.

**djmdContent**
The Rekordbox database table holding one row per track: file path (`FolderPath`), title,
artist, BPM, key, and so on. `FolderPath` is the field that goes stale when files move, which
is what `apps/reconcile` repairs.

**djmdCue**
The Rekordbox table holding hot cues and loops. **Cues come from here, not from ANLZ**: the
ANLZ `PCOB`/`PCO2` cue sections are empty in rekordbox 6 and 7. Getting this backwards is a
day lost. Open DJ maps Kind 1-8 to hot-cue slots A-H via `apps/adapters/rekordbox/cue_kind.py`
(issue #4069: D-H integers unproven; see an internal file). Kinds 9 to 11
are not yet verified and are excluded from both read and write paths.

**master.db / master.plain.db**
Rekordbox's SQLite database is encrypted (SQLCipher). `data/master.plain.db` is a **static
decrypted working copy**. Refreshing it means re-decrypting and then
`rm -rf an internal directory/`, because the cache embeds djmdCue-derived cues.

**TSAF**
Algoriddim's binary serialization inside djay Pro's `MediaLibrary.db` (magic bytes `TSAF`). Most
payload columns are TSAF blobs, not plain SQL fields. Full distinction and traps:
an internal file.

Critical: rekordbox's recent writes live in **`master.db-wal`**, so copying `master.db` alone
silently misses them and the copy looks merely out of date rather than broken. Copy db + wal +
shm together, then `sqlcipher_export`.

**Cloud Library Sync**
A Pioneer feature that syncs a library across devices. This project holds no state for it,
which is why the reference screenshot shows a cloud icon on every row while this build shows
one only for genuinely streaming rows.

## This project's own concepts

**stable_id**
The primary key for a track across every vendor, computed by a three-tier algorithm:
ISRC, then chromaprint acoustic fingerprint, then path+size+duration. Three tiers because each
alone is insufficient: ISRC is authoritative but often absent, fingerprinting is robust to
re-encoding but costly, and path-based identity breaks the moment a file moves.

**stable_id tier**
The stored rung for how that `stable_id` was minted: `isrc`, `fingerprint`, or `inferred`
(`tracks.stable_id_tier`). CloudSync hash-pending and dedup policy read the tier, not just the
hash. Full distinction and traps: an internal file.

**Seven-rail safety harness**
The mandatory shape of every live write to a vendor library DB (`LiveWriteSession` in
`apps/sync/safety.py`), listed in full in the
[developer guide](developer-guide.md#safety-the-seven-rail-harness). Older docs say "six rails".

**open-dj**
The vendor-neutral, provenance-aware metadata format this project defines, specified in
`open-dj/` under CC-BY-4.0 separately from the Apache-2.0 code, with a JSON Schema, a
conformance corpus, and per-vendor adapter mappings. Reference implementation at
`apps/open_dj/`. It is the concrete anti-lock-in play, not merely an internal serialisation
format. See `docs/architecture/open-dj.md`.

**EAV**
Entity-Attribute-Value. Track fields are stored as rows in `track_fields`
(stable_id, field, value, source, observed_at, confidence) rather than as columns, so a new
field needs no migration and every value carries its **provenance**.

**Provenance**
The record of which source produced the value, when, and what confidence that source
reported. Confidence is not used to pick between conflicting writes. It is what lets the UI
tell the truth about a number rather than presenting every value as equally authoritative.

**provenance envelope**
The wire and EAV object shape `{value, source, confidence?, modified_at}` on analysed fields
in **open-dj** and `track_fields`. Distinct from bare scalars that drop authorship on import.
Full distinction and traps: an internal file.

**Derivative, not authoritative**
The design rule that `state.db` can be wiped and rebuilt from vendor databases at any time,
and that nothing in it is the last copy of anything. This is what makes aggressive tooling
safe. (Whether it still holds for user-originated edits is tracked as an open question.)

**Event bus**
The in-process queue in `apps/shared/state/events.py`, with a durable tail in the `events`
table written inside the same transaction as the state change. 89,903 events at last count.
Consumers that miss a live event can rebuild from a cursor.

**Warm / wired / cold**
This project's tiering for how far a module has travelled toward the performance rig. Warm:
serving real data today. Wired: endpoint exists and the UI calls it, but no data has been
created yet. Cold: built and tested, not yet surfaced. Cold does not mean dead.

## Audio, DSP and separation

**Stem separation**
Splitting a finished mix back into constituent parts. Two layouts exist here and the
distinction is load-bearing:

- **demucs4** - four parts (vocals, drums, bass, other), from Meta's Demucs.
- **roformer2** - two parts (vocals, instrumental), from a Mel-Band RoFormer model. The
  instrumental part *already contains drums*, so a DRUMS control on a roformer2 deck would be
  a no-op and is therefore rendered inert rather than shipped as a dead button.

A manifest that does not declare its `layout` is rejected at the API edge; there is no default.

**Stem bundle / manifest**
A directory per track under an internal directory containing the separated audio
plus a `manifest.json` declaring `schema_version`, `model`, `layout` and file list. Three
schema versions exist on disk (v1, v2, v3).

**demucs**
The stem-separation model used for the original four-part bundles. Runs only in standalone
PEP 723 scripts under `uv run`; torch never enters the repo venv.

**RoFormer / Mel-Band RoFormer**
A newer separation architecture with materially better vocal separation than demucs
(published MUSDB vocal SDR roughly 1.5 to 2.5 dB higher). Note the name: Mel-Band RoFormer is
not the same as BS-RoFormer, though they share authors.

**SDR**
Signal-to-Distortion Ratio, in dB. The standard objective measure of separation quality.
Useful context for this project's bar: differences between demucs variants were 0.07 to
0.35 dB, while the audibility threshold used here is around 0.2 dB.

**MUSDB**
The standard public benchmark dataset for separation. Caveat recorded in this repo: it is
live-band material and does not represent an electronic catalogue, so MUSDB scores are a
starting signal, not a verdict. Verify by ear on real library material.

**IoU**
Intersection over Union. Used here to compare a derived vocal-region mask against **PVDI**
ground truth (roughly 0.76 for the demucs gap-fill).

**vocal-cache**
an internal directory, holding derived vocal regions for tracks lacking
**PVDI**. Merged into the `/anlz` response and listing rows so the UI need not care whether
bars came from rekordbox or from separation.

**Quantize (Q)**
Snapping cue, seek and loop operations to the analysed **PQTZ** beat grid. A missing or
invalid grid fails loudly rather than falling back to a synthetic one.

**Beat Sync, BAR vs BEAT**
Matching one deck's tempo and phase to another. **BAR** (the default) PREFERS an exact lock
preserving PQTZ beat numbers 1->1 through 4->4, so bar structure is maintained where it can be.
Where only a 0.5x/2x fold fits the pitch range, BAR folds and warns in orange rather than
refusing the lock (pin 9bf12adccb45) - the warning is what says the bar count no longer holds.
**BEAT** is an explicit opt-out permitting 0.5x and 2x half/double normalization silently.
Beat Sync Max ON forces BAR and requires downbeats (PQTZ n=1, beat 1 of the bar phase) to stay
aligned over the mix.

**Master Tempo (MT)**
Key-preserving tempo change, i.e. time-stretch without pitch shift, via a pinned
`signalsmith-stretch` 1.3.2 AudioWorklet. Worklet timeouts and processor errors are terminal,
never silently degraded.

**Camelot / key notation**
The harmonic-mixing wheel notation (`7A`, `12B`) that makes compatible keys adjacent numbers.
Used by the next-track suggester.

**Hot cue**
A saved jump point in a track, slots A to H in the rig, read from **djmdCue**.

**Output presentation clock**
The clock that public `position_ms`, `audible` and `transport_pending` must be derived from,
together with acknowledged schedule revisions. `AudioContext.currentTime` is only the control
and render *planning* clock. Reading position from `currentTime` makes the waveform lie about
where the music is. See `docs/architecture/audio-timing.md`.

**Transport-audible vs heard**
Two different questions that the single word "audible" has been used for, and confusing them
corrupts a recorded set. `DeckState.audible` answers the FIRST: the output presentation clock
says this deck's schedule is being presented. It knows nothing about the mixer, which is a
separate gain stage downstream, so a deck pre-cued in the headphones with its channel fader
down, or with the crossfader parked on the other bus, is transport-audible while the room
hears silence. Anything asking "did the audience hear this" must also require non-zero gain
through the master path -- trim, channel fader, crossfader, master -- which is what
`deckWasHeard()` in `apps/webui/frontend/src/lib/sets/deck-audibility.ts` does before
reporting a deck to the set recorder. Shipped forwarding the raw flag in PR #650 and fixed
after review; the symptom was `track_loaded` rows for tracks nobody played.

Four things silence a deck the transport calls audible, and the last two keep being read
backwards. They are: the mixer chain (trim, fader, crossfader, master); the final master-mute
node; every stem part gained to zero; and `?extroute=`.

The stem test is not "is every control muted", because SOLO silences every part it did not
select: a deck with VOCAL soloed AND muted plays nothing while two of its three controls read
unmuted. So it calls the engine's own `stemPartGains` rather than re-deriving the rule.

External routing REPLACES the internal master rather than adding to it. `_ensureGraph` runs
`_masterGain.connect(_masterMuteGain)` only in the `routing === null` branch, so under a
partial map an UNMAPPED deck reaches the headphone monitor and no speaker, which is the
opposite of the mapped case.

EQ is deliberately still not gated: it is dB shelving, so
"cut enough to be silent" is a real threshold, and a wrong one deletes a play with no record
that anything was removed.

**Observation clock floor**
The rule that a deck observation's `observed_at` may not go backwards, enforced on both sides
of `POST /api/sets/deck-observations`. It is scoped to the RECORDING SESSION, not to the
process: `apps/sets/record.py` builds a fresh `OpenDjDeckSource` per recording, so the
server's `_last_submitted_at` starts null for each one, while persisting across requests
within one. A client that carries its floor across a session boundary is therefore stricter
than the server, and a wall clock that regresses between two sets makes it refuse an entire
set the server would have taken.

The general trap, which bit twice in one review round: any staleness gate keyed on a wall
clock that can move backwards is wrong in the same way, so finding one is a reason to grep for
the others rather than to fix the reported one. The second instance here was
`lastRecorderPollMs`, where a negative elapsed read as "polled very recently" and the emitter
sat out a whole set without asking who was recording.

## Transitions and mixing

This section fixes the words the transition work will use, so specs, code and UI say the same thing (agreed Tue 27 Oct 2026).
Entries marked "Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026" name things that are not yet in the codebase.

Spotify's lane and preset names are kept verbatim, British spelling included. Precedence when two
sources disagree: Spotify's own editor strings for lane and preset names, the AutoDJ canon document
 for plan vocabulary, Mixxx's glossary for
generic DJ terms it defines, a named standard otherwise.

### Time and structure

**Beat**
The basic pulse of the track; in 4/4 dance music one quarter note, the unit of the beat grid and of loop lengths. Used: Everywhere; Spotify loop sizes count beats (8-beat loop). Checked against: Mixxx glossary, https://manual.mixxx.org/2.5/en/glossary (defines beatgrid, not beat).

**Bar**
Four beats in 4/4; the unit Spotify's region lengths (2, 4, 8 bars) count. Used: the proposed plan fields window.bars, at_bar, over_bars and ramp_to_in_over_bars (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Checked against: Spotify Mix editor, seen Tue 27 Oct 2026; the AutoDJ canon document.

**Downbeat**
Beat 1 of a bar. Spotify draws green downbeat markers; Bittner's transition candidates are downbeats; Open DJ stores bar phase with the grid. Used: Mix points, bass swaps and cuts land on downbeats. Checked against: Bittner et al., "Automatic playlist sequencing and transitions", ISMIR 2017.

**Beat grid**
The list of beat positions, with downbeats, for a track, plus a confidence; Mixxx: 'A series of markers that point to the location of beats within the track'. Used: Spotify offers bar lengths only when it detected a clear grid. Checked against: Mixxx glossary, https://manual.mixxx.org/2.5/en/glossary; Spotify Mix editor, seen Tue 27 Oct 2026.

**Bar phase**
Which beat of the bar a grid position is; untrusted when the downbeat is uncertain even if beats are. Used: on main, the optional beatgrid flag `bar_phase_untrusted`, read strictly by `apps/analysis/lane_payloads_shared.py:102-113`. Checked against: Open DJ's own definition.

**Phrase**
A group of bars that forms one musical unit, commonly 8, 16 or 32 in dance music; phrase boundaries are where sections change. Used: the `next_phrase` duration anchor of the agent CLI (`apps/opendj_cli/verbs.py:25`); MIK 11 Pro phrase matching. Checked against: Mixxx glossary, https://manual.mixxx.org/2.5/en/glossary; the AutoDJ canon document.

**Section**
A labeled structural span: intro, verse, build, drop, breakdown, outro. Used: Open DJ sections with DJ labels (apps/analysis_structure). Checked against: Open DJ's own definition.

**Intro, outro**
The first and last sections of a track; the usual home of the cue-in (intro of B) and cue-out (outro of A). Used: Mixxx Auto DJ uses intro and outro cue markers. Checked against: Mixxx glossary, https://manual.mixxx.org/2.5/en/glossary (cue marker entry).

**Cue, hot cue**
Mixxx: 'A reference point in the track usually placed on the position the DJ wants the track to start at by default'; a hot cue is an additional reference point. Used: rekordbox cues come from djmdCue. Checked against: Mixxx glossary, https://manual.mixxx.org/2.5/en/glossary.

**Cue-in bar, cue-out bar**
The bar in B where the transition starts playing B, and the bar in A where A begins leaving. Preferred over mix-in point and mix-out point in Open DJ docs. Used: the plan fields in.window.start_bar and out.window.start_bar (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Checked against: Open DJ's own definition.

### Transition anatomy

**Transition**
The span during which two tracks are both audible, or the instant one replaces the other, plus the automation applied; Spotify makes one per adjacent pair in a mixed playlist. Used: Spotify Edit transition sheet; the Open DJ TransitionPlan (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Checked against: Spotify support page, "Mixed playlists".

**Mix region (Spotify) = window (Open DJ)**
The span of bars over which the transition's automation runs. Spotify: 2, 4 or 8 bars, grid required. Open DJ: out.window and in.window, each start_bar plus bars, typically 8 to 32 (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Used: The dark rounded rectangle in Spotify's editor; the 8 bars label. Checked against: Spotify Mix editor, seen Tue 27 Oct 2026; the AutoDJ canon document.

**Mix point**
Spotify's green line: the downbeat the region's automation is centered on; the midpoint of the region for its symmetric presets. The proposed Open DJ plan has no single mix point: events are at_bar offsets from the window start (bar 0), and an anchor says where the window snaps (window or next_phrase) (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Used: Bass swaps and cuts land on it. Checked against: Spotify Mix editor, seen Tue 27 Oct 2026; the AutoDJ canon document.

**Lane**
One automation track in Spotify's editor. Five: Volume, EQ, Filter, Effects, Looping. Open DJ has no lane object; a plan event sets or ramps a control (fader, eq_low, filter, FX, loop) instead. Used: Spotify presets lock the lanes; Custom edits them. Checked against: Spotify Mix editor, seen Tue 27 Oct 2026.

**Preset (Spotify) = style (Open DJ)**
A named combination of lane settings. Spotify: Fade, Rise, Blend (documented), Wave, Melt, Slam (reviewer-reported), plus Auto and Custom. Open DJ styles: cut, drop_swap, filter_sweep, bass_swap_blend, long_blend, echo_out, stem_swap, loop_extend (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). On main, `filter_sweep` exists only as a class label of the recorded-set transition classifier (`apps/sets/classify/__init__.py:9`), not as a style. Used: Spotify preset picker. Checked against: Spotify Mix editor, seen Tue 27 Oct 2026; Spotify support page, "Mixed playlists".

**Auto (Spotify) = propose (Open DJ)**
The per-pair chooser that picks a preset and a region for each transition. Open DJ: a propose step scored by a pair score, score_pair (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026; the `_score_pair` in `apps/spotify/matcher_adapter.py` is an unrelated track matcher). Used: Spotify: 'Auto transitions for all tracks'. Checked against: Spotify support page, "Mixed playlists".

**Custom (Spotify) = hand-edited plan**
User-edited lanes; draggable curves since about Jul 2026. Open DJ: a TransitionPlan edited by hand or by the try-er (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Used: Custom chip in the preset row. Checked against: Spotify Mix editor, seen Tue 27 Oct 2026.

**Smart Reorder (Spotify) = ordering stage (Open DJ)**
One-tap reordering of a mixed playlist 'with BPM and key' (Spotify's words); in Open DJ the PLAY IT beam solver (`apps/dj_copilot/solver.py`) orders tracks today. Used: Mix, Edit, Smart Reorder. Checked against: Spotify newsroom, Wed 25 Feb 2026.

**Mixed playlist**
A playlist with Mix on: transitions are applied at playback in real time, the source audio is never re-rendered. Used: Spotify Premium only; Connect plays it plain. Checked against: Spotify support page, "Mixed playlists".

### Volume lane

**Crossfade**
A simultaneous fade-out of A and fade-in of B across the region. Used: Spotify Volume options Smooth crossfade and Crossfade. Checked against: standard audio engineering usage; Spotify Mix editor, seen Tue 27 Oct 2026.

**Equal-power (constant-power) crossfade**
Gains follow cos and sin of the position so summed power stays constant; each track sits at -3 dB at the midpoint; no perceived dip. Spotify's Smooth crossfade and the proposed Open DJ default volume law (hygiene, mimicked). Used: Fade preset. Checked against: standard audio engineering usage; Mixxx crossfader curve.

**Linear crossfade**
Gains sum to 1; each track at -6 dB at the midpoint, which reads as a dip for uncorrelated material. Used: Spotify's plain Crossfade option (shape assumed, unverified). Checked against: standard audio engineering usage.

**Overlap**
Both tracks near full gain for the region: B reaches full near the start, A leaves near the end (shape inferred from the name, unverified). Used: Rise, Blend, Wave presets. Checked against: Spotify Mix editor, seen Tue 27 Oct 2026 (name only).

**Fade in fade out**
B fades from 0 to full over the first half of the region; A fades from full to 0 over the second half (traced from the live editor). Used: Melt preset; the live Custom example. Checked against: Spotify Mix editor, seen Tue 27 Oct 2026.

**Cut in fade out, Fade in cut out, Center cut**
Spotify's step variants: a cut is a step change on a downbeat; the other side fades. Center cut = Slam. Used: Spotify Volume options. Checked against: Spotify Mix editor, seen Tue 27 Oct 2026 (names); shapes assumed, unverified. On main (#10154) these are the volume lanes `cut_in_fade_out`, `fade_in_cut_out` and `center_cut`; every cut is a step set on its bar.

**Dissolve, Surge**
Fade in, cut out, end bass swap, high-pass half out: B fades in over bars 1 to 4 under A, A holds full while its highpass closes about halfway, then A cuts on the region end as B's lows land. The Open DJ `dissolve` style on main (#10154). Used: Spotify Dissolve and Surge presets. Checked against: the nine Spotify captures, the internal planning notes 1.1.

**Slam**
A hard swap on the mix-point downbeat: A to 0, B to full, no EQ or filter. Used: Spotify Slam preset; the proposed Open DJ cut style. Checked against: LETT Music, Make Tech Easier (reviewer-reported).

**Fader, crossfader**
Fader: the per-deck channel gain, 0 to 1, a linear multiplier before the crossfader. Crossfader: the between-decks control; Mixxx: 'a slider that determines how much each deck of audio contributes to the main output'. Used: on main, the page mixer's channel fader and crossfader (`apps/webui/frontend/src/lib/rb/deck-channel-graph.ts`) and the offline plan's `crossfader` ramp (`apps/audio-engine/src/plan.rs:1-15`). Checked against: Mixxx glossary, https://manual.mixxx.org/2.5/en/glossary.

**Trim (trim_db)**
A static per-deck gain offset applied before the fader to match loudness between the two tracks. On main the TRIM knob maps 0 to 1 onto 0 to 2x amplitude, 0.5 = unity (`apps/webui/frontend/src/lib/player/constants.ts:31-32`); a plan field in.trim_db that sets B's trim to match A is Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026. Used: TRIM knob; loudness matching. Checked against: the AutoDJ canon document.

### EQ lane

**EQ (equalizer)**
Mixxx: 'allows the sound in specified frequency bands to be amplified or reduced'. Open DJ: three bands, a 250 Hz low shelf, a 1.2 kHz mid bell and a 5 kHz high shelf; knob 0 is -26 dB, 0.5 flat, 1 is +6 dB (`apps/webui/frontend/src/lib/player/constants.ts:24-40`). Used: Spotify EQ lane; the proposed plan control eq_low. Checked against: Mixxx glossary, https://manual.mixxx.org/2.5/en/glossary.

**Isolator vs shelving EQ**
An isolator splits the spectrum with crossover filters (Linkwitz-Riley, Bessel) so a band can be cut fully with steep slopes; a shelf cuts by a bounded amount. Open DJ's LOW is a shelf whose floor is -26 dB, reached only well below the 250 Hz corner, so a turned-down track still leaks bass. Used: The bass swap's effectiveness depends on this. Checked against: `apps/webui/frontend/src/lib/player/constants.ts:24-29`; Mixxx EQ effects.

**Kill**
Setting a band's gain to its minimum in one step (isolator) or to its floor (shelf). Used: Mixxx kill buttons; Open DJ EQ knob 0 (-26 dB, a deep cut, not silence). Checked against: Open DJ's own definition.

**Bass swap (center, end)**
The step where A's low band is killed and B's low band restored, on a downbeat. 'Centre bass swap' (Spotify's spelling) = at the mix point; 'End bass swap' = at the region end. The proposed Open DJ bass_swap_blend style sets eq_low 0.0 on A and 0.5 on B at the swap bar (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Used: Fade, Wave, Melt (center); Rise (end). Checked against: Spotify Mix editor, seen Tue 27 Oct 2026; the AutoDJ canon document.

**3-band fade**
The three bands crossed in sequence instead of one swap; one reading of the name is highs first, mids next, lows last (unverified). Used: Blend preset. Checked against: Spotify Mix editor, seen Tue 27 Oct 2026 (name only).

**Double kick, two basslines**
Both low bands audible at once during the swap; a proposed metric is bass overlap in bars, measured from per-deck renders. Used: a failure to avoid in any overlap. Checked against: Sowula and Knees, "Mosaikbox", ISMIR 2024.

### Filter lane

**Low-pass filter (LP)**
Passes frequencies below the cutoff. 'Low-pass in': B enters dark with the cutoff low and opens upward. 'Low-pass out': A's cutoff closes downward so A goes dark. Used: Rise (in), Wave (in and out). Checked against: Spotify support page, "Mixed playlists"; Spotify Mix editor, seen Tue 27 Oct 2026.

**High-pass filter (HP)**
Passes frequencies above the cutoff. 'High-pass in': B enters thin with the cutoff high and the cutoff falls to open. 'High-pass out': A thins as the cutoff rises. Used: Rise (out), Melt (in and out), the live Custom example. Checked against: Spotify support page, "Mixed playlists"; Spotify Mix editor, seen Tue 27 Oct 2026. 'High-pass filter half out' (Dissolve, Surge): A's highpass closes only halfway, the filter move `hp_half_out` on main (#10154).

**Cutoff, resonance (Q), sweep**
Cutoff: the -3 dB frequency of the filter. Resonance: a gain peak at the cutoff, set by Q. Sweep: the cutoff moving over time; a high Q rings audibly. Used: Open DJ's per-deck FILTER knob, bipolar: center off, one way LP, the other HP, Butterworth Q 0.707 (see the mixer PRD, `docs/prd/mixer-eq-filter-crossfader.md`). Checked against: standard audio engineering usage; AbsoluteGeeks (resonance in Spotify).

**Filter taper law**
The mapping from knob position to cutoff frequency: Mixxx ships a dB-domain audio taper with a cliff; Open DJ's recommended law is a clamped exponential that tracks it. Used: an internal file. Checked against: an internal file (Mixxx as oracle).

### Effects lane

**Echo**
A delay line with feedback producing repeating, decaying copies. 'Echo ½' reads as a half-beat delay time (vimj's reading of the string, unverified). Used: Spotify Effects option Echo ½ cut end; the proposed Open DJ echo_out style (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Checked against: Spotify Mix editor, seen Tue 27 Oct 2026; vimj clone PR (client strings, Mon 19 Oct 2026; unverified).

**Delay**
A single repeat with no feedback (vimj's reading of Spotify's 'delay ½ and ¾'). Used: Spotify Effects lane. Checked against: vimj clone PR (client strings, Mon 19 Oct 2026; unverified).

**Reverb wash**
A reverb send ramped up so the outgoing dissolves into its own reverb tail. Used: Spotify 'reverb out center / cut end / out end' per the client strings. Checked against: vimj clone PR (client strings, Mon 19 Oct 2026; unverified).

**Tail**
What an effect keeps producing after its input stops: the remaining echoes or the reverb decay. Used: The thing a cut must not fight. Checked against: standard audio engineering usage.

**Cut end, out end, out center**
Spotify's effect placements as the client strings name them: 'cut' stops the effect with the track at the region end; 'out' lets it ring on past the end; 'center' starts it at the mix point. Used: Effects lane option suffixes. Checked against: vimj clone PR (client strings, Mon 19 Oct 2026; unverified).

**Pre-fader vs post-fader insert**
Where the effect sits in the signal path. Pre-fader: pulling the fader also kills the wet tail. Post-fader (or a send): the tail survives the fader. On main the page's channel chain is TRIM, EQ, FILTER, CUE send, fader, crossfader (`apps/webui/frontend/src/lib/rb/deck-channel-graph.ts:56-107`); where a future echo-out insert would sit is unverified. Used: Echo-out design. Checked against: Mixxx engine signal path.

**Tail Intrusion Ratio**
A proposed render metric: the effect tail's energy during the first incoming bar relative to the incoming's own energy, in dB; flags a tail fighting the new kick (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Used: Render metric. Checked against: Open DJ's own definition.

**Brake, backspin, riser, gate**
Cut moves not in Spotify: brake slows the tempo to a stop like a stopped turntable; backspin spins it backward; a riser is a noise or pitch sweep up into a drop; a gate mutes rhythmically. Used: candidate Open DJ FX moves. Checked against: standard DJ usage; djay Automix AI's Riser and Echo transitions (Algoriddim product page).

### Looping lane

**Beat loop (n-beat loop)**
A loop n beats long with its start snapped to the grid. Spotify's '8-beat loop' is 2 bars; the editor shows the loop as the outgoing track's opening beats of the region repeated until the region ends. Used: Spotify Looping lane; the proposed Open DJ loop_extend style (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Checked against: Spotify Mix editor, seen Tue 27 Oct 2026; vimj clone PR (client strings, Mon 19 Oct 2026; unverified).

**Loop halving**
Successive halving of the loop length (8, 4, 2, 1 beats) that rolls into the cut; in Spotify's option list per the client strings, semantics unverified. Mixxx: loop_halve halves an active loop. Used: Spotify Looping lane; Mixxx loopingcontrol. Checked against: vimj clone PR (client strings, Mon 19 Oct 2026; unverified); Mixxx 2.5 (https://manual.mixxx.org/2.5/en/).

**Loop roll**
A momentary loop that, when released, resumes playback where the track would have been without it (slip), so the groove is not lost. Used: Mixxx beatlooproll; a candidate Open DJ primitive. Checked against: Mixxx 2.5 (https://manual.mixxx.org/2.5/en/).

**Loop seam**
The jump from the loop end back to its start; audible as a click unless on matching sample values or crossfaded. Used: a trap for any structure edit. Checked against: Mixxx 2.5 (https://manual.mixxx.org/2.5/en/); standard audio engineering usage.

**Slip mode**
Playback position keeps advancing under a loop or scratch so release lands in time. Used: Mixxx slip; a requirement for loop rolls. Checked against: Mixxx 2.5 (https://manual.mixxx.org/2.5/en/).

### Tempo and key

**BPM, tempo**
Mixxx: 'BPM is used as a measure of tempo in music'. Spotify shows BPM per track in a mixed playlist. Used: Everywhere. Checked against: Mixxx glossary, https://manual.mixxx.org/2.5/en/glossary.

**Beatmatching, sync, phase**
Beatmatching, Mixxx: 'A mixing technique used to establish a similar tempo with two or more tracks'. Sync: 'automatically adjust a track's tempo and phase to be in sync with another deck'. Phase: the offset between the two tracks' beats and bars; phase correction nudges a deck to align. Used: Open DJ Beat Sync. Checked against: Mixxx glossary, https://manual.mixxx.org/2.5/en/glossary.

**Tempo ratio, stretch percent**
Target BPM over native BPM, minus one, in percent. A proposed Open DJ policy is sync within 6 percent, glide within 8, a cut move beyond (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Used: Render metric stretch percent. Checked against: Open DJ's own definition.

**Tempo glide (ramp)**
The playback tempo moving gradually from A's to B's over part of the region. Bittner: per-beat time-stretch; Open DJ: the plan fields tempo.mode plus ramp_to_in_over_bars (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Used: the proposed TransitionPlan tempo block. Checked against: Bittner et al., "Automatic playlist sequencing and transitions", ISMIR 2017; the AutoDJ canon document.

**Time-stretch, key lock**
Time-stretch changes tempo without changing pitch (Mixxx offers Rubber Band and SoundTouch engines). Key lock, Mixxx: 'the tempo of the track will change but the pitch remains consistent'. Used: Open DJ keylock. Checked against: Mixxx glossary, https://manual.mixxx.org/2.5/en/glossary.

**Pitch shift (semitones)**
Changing pitch without changing tempo, in semitones; MIK Pitch Shift re-keys a track by one semitone and regenerates suggestions. A plan field in.key_shift_semitones is Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026. Used: Harmonic mixing; Mixxx key sync. Checked against: mixedinkey.com/pro; Mixxx glossary, https://manual.mixxx.org/2.5/en/glossary.

**Key**
Mixxx: 'Short for musical key (i.e. C major)'. Used: Shown per track in Spotify as Camelot. Checked against: Mixxx glossary, https://manual.mixxx.org/2.5/en/glossary.

**Camelot notation**
MIK's wheel: minor keys 1A to 12A, major keys 1B to 12B, adjacent numbers a fifth apart, same number A and B relative. Spotify's editor shows Camelot keys (9B, 8B). OpenKey is Traktor's equivalent (1m to 12m, 1d to 12d). Used: Spotify, MIK, Open DJ apps/shared/harmonic.py. Checked against: mixedinkey.com/camelot-wheel.

**Key distance, Camelot moves**
Steps around the wheel: 0 same; plus or minus 1 fifth or fourth; A to B relative; +2 energy boost (whole tone); +7 equals -5, a semitone (jaws); -3 minor third (pay attention); +4 major third; -2 energy drop; diagonal (B to A +1, A to B -1); +3 with letter swap, parallel. Used: `CAMELOT_RULES` (`apps/shared/harmonic.py:198`). Checked against: mixedinkey.com/camelot-wheel; apps/shared/harmonic.py.

**Key clash**
Dissonance when tonal material from both tracks is audible at once; Bittner found it a minor cause of failed transitions once vocals and bass are handled. Used: a candidate chooser rule, a large key distance means a cut move or a drums-only overlap. Checked against: Bittner et al., "Automatic playlist sequencing and transitions", ISMIR 2017.

**Key confidence**
The detector's confidence in its key estimate, 0 to 1. The MIK backend defaults a missing value to 1.0 (`apps/analysis/backends/mik.py:83`), which reads as full confidence. Used: confidence bands for harmonic choices (thresholds not yet fixed). Checked against: `apps/analysis/backends/mik.py`.

**Energy (MIK)**
MIK's 1 to 10 per-track intensity rating; an energy boost is a +2 Camelot move, an energy drop -2; a key change alone does not change energy. Used: Ordering cost; the goal curve. Checked against: mixedinkey.com/camelot-wheel.

### Loudness

**LUFS, LU**
Loudness Units relative to Full Scale per ITU-R BS.1770: K-weighted, gated. Integrated = whole track; short-term = 3 s window; momentary = 400 ms. One LU is one dB on that scale. Open DJ scans LUFS per track (apps/analysis_loudness); Mosaikbox normalizes to -14 LUFS. Used: Trim; seam metrics in LU, not dB. Checked against: ITU-R BS.1770-4 and EBU Tech 3341; Sowula and Knees, "Mosaikbox", ISMIR 2024.

**Loudness continuity**
#3873's metric: the largest LU gap between the summed seam loudness and a straight line between the two tracks' loudness. Used: Render metric. Checked against: PR #3873 (draft, not on main).

**Summed loudness bump**
Two tracks at full gain sum to up to +3 LU above either for uncorrelated material (and up to +6 dB on correlated peaks); the midpoint problem of any overlap. Used: a failure to avoid in any overlap. Checked against: standard audio engineering usage.

**Headroom, clipping**
Headroom: the margin below 0 dBFS; clipping: a sample exceeding full scale. Used: Summing two decks. Checked against: standard audio engineering usage.

**ReplayGain**
Mixxx's normalization: 'normalizes audio data in a non-destructive way'; Open DJ uses LUFS plus trim instead. Used: Not used in Open DJ. Checked against: Mixxx glossary, https://manual.mixxx.org/2.5/en/glossary.

### Stems and structure

**Stem**
One of the separated sources of a track (demucs 4: vocals, drums, bass, other) stored as an Open DJ stem bundle. Not the same as an NI STEM file, a 4-stem container (.stem.mp4) that Mixxx 2.6 plays. Used: Open DJ stems (apps/stems); Mixxx. Checked against: mixxx.org; Open DJ's own definition.

**Stem swap**
A transition that exchanges one stem between decks, for example A's drums under B's vocals. Used: the proposed Open DJ stem_swap style (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Checked against: Open DJ's own definition; djay Neural Mix transitions (Algoriddim product page).

**Vocal clash**
Two vocals audible at once; metric: vocal overlap seconds or bars; Mosaikbox attenuates vocals on overlaps over 2 s. Used: a failure to avoid in any overlap. Checked against: Sowula and Knees, "Mosaikbox", ISMIR 2024.

**Separation artifact, SI-SDR**
Bleed and smearing exposed when a subset of stems plays; SI-SDR (scale-invariant signal-to-distortion ratio, dB) measures separation quality. Used: a gate on stem-subset playback. Checked against: standard source-separation usage.

**Structure edit**
Extending or shortening a track by looping a phrase, skipping a section or jumping: loop_extend; double drop (aligning two drops); rolling and relaxed transitions (the DnB auto-DJ). Used: the structure-edit transition family. Checked against: Vande Veire and De Bie 2018.

### Choosers and evaluation

**Planner, executor, critic**
The canon's split: the planner proposes a TransitionPlan, the executor performs it on the page, the critic scores the result from the render and the live capture (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Used: Canon architecture. Checked against: the AutoDJ canon document.

**TransitionPlan**
The canon's JSON: out and in sides (deck, track, window), anchor, style, tempo (mode, ramp_to_in_over_bars), events (at_bar, deck, do or set or ramp, over_bars), intent, rationale. Windows are absolute bars in each track's grid; event bars count from the window start (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). On main the nearest shipped shape is the Rust engine's offline plan, events at absolute times or at a deck's bar (`apps/audio-engine/src/plan.rs:1-15`). Used: the proposed plan contract. Checked against: the AutoDJ canon document.

**Window quality, score_pair**
A window is a candidate span where a transition may start or end, scored for quality; score_pair combines key, tempo, vocal and window-quality terms into one pair score with reasons (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Used: the proposed chooser. Checked against: Open DJ's own definition.

**Propose, compile, validate (simulate)**
Propose picks style, windows and plan for a pair; compile turns them into page ramps; validate dry-runs the plan bar by bar and returns errors, warnings and metrics (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Used: the proposed chooser pipeline. Checked against: Open DJ's own definition.

**Offline render, render metrics**
Producing the transition's audio with the Rust engine's offline plan renderer (`apps/audio-engine/src/plan.rs`, on main) at about 150x real time for two decks (an internal decision record, decision 7 and the C++ section); proposed metrics on that audio: beat offset in ms, downbeat phase, LUFS seam delta in LU, bass overlap bars, vocal overlap bars, key relation, stretch percent. Used: The try-er's evidence. Checked against: the AutoDJ canon document.

**Parity capture**
Recording what the live page actually plays and comparing it with the offline render, within a tolerance in ms and LU still to be fixed, so the preview is what plays (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Used: a gate on the try-er. Checked against: Open DJ's own definition.

**Try-er**
A one-click way to audition a transition candidate on the user's own tracks: propose the top K candidates for a pair, render them, show each with its metrics, A/B them, pick one, write it back as the pair's plan; every pick is a labeled example for the chooser. Its API endpoint name is not fixed (Proposed Open DJ vocabulary, not on main as of Tue 27 Oct 2026). Used: the automix PRD (`docs/prd/automix-and-transitions.md`). Checked against: Open DJ's own definition.

**Calibration, Bradley-Terry, taste vs hygiene**
Calibration: fitting a measurable proxy to the product owner's blind ratings. Bradley-Terry: a model turning pairwise preferences into a scale. Taste choices are calibrated; hygiene factors are mimicked from a named reference (decided Tue 27 Oct 2026). Used: every PRD's section 7. Checked against: the quality-signal rule (`docs/prd/README.md`).

**Hamiltonian path, TSP, beam solver**
Ordering a playlist as a shortest path through all tracks: HAM-1 greedy from a seed, HAM-2 two-ended, TSP a cycle (Bittner). Open DJ's PLAY IT beam solver searches orderings with a goal curve and pins. Used: Smart Reorder equivalent. Checked against: Bittner et al., "Automatic playlist sequencing and transitions", ISMIR 2017; apps/dj_copilot/solver.py.

**Agent-native parity**
Every UI action has an API or CLI equivalent so agents can drive the same flow; the try-er's render-and-score call is the parity surface. Used: House rule. Checked against: the agent-native parity rule (see Process and tooling below).

## Process and tooling

**Fan-out**
Building two or more features in parallel across separate git worktrees and branches, by any
mix of agents. Governed by the internal planning notes. One feature on one branch is not
a fan-out.

**Lane**
A file or router with a single owner during a fan-out. Others build against its contract
rather than editing it, to avoid merge collisions.

**Ledger / progress-tree**
an internal file, the canonical record of what is being built and by whom. Claiming a
node before starting work is the locking mechanism during a fan-out. Viewable at
`/progress-tree`.

**Agent-native parity**
The project-wide rule that every UI interaction must have a matching CLI, IPC or HTTP endpoint
so agents can drive the same flow. In the rig this is `performance-ipc.svelte.ts`; a control
wired straight to the engine, bypassing the dispatcher, is a defect even if it works, because
it is invisible to automation.

**PEP 723**
The Python standard for inline script dependency metadata, letting a single-file script
declare its own dependencies and run under `uv run` with no shared environment. This is how
torch and demucs stay out of the repo venv.

## Project vocabulary

Words the project's own docs, PRDs and issues use without defining them. Added Tue 27 Oct 2026.

**The product owner (the maintainer)**
the maintainer is the project's founder and product owner. Where a doc says "the maintainer", it means the person
whose decisions settle scope and whose blind ratings every taste calibration is fitted to (see
"Calibration, Bradley-Terry, taste vs hygiene" above).

**IDD**
Issue-driven development: the fleet of agent lanes that each take one
GitHub issue with acceptance criteria, then plan, build, review, open the PR and merge it. A lane
marks the issue it took with the `lane:idd` label. Board and hand-off rules:
an internal file; its merge gate: an internal decision record.

**Ship mode**
A merge setting for automated build lanes (Sep 2026). Before a PR opens, the lane runs a
diff-scoped test set (affected tests first, then the fast subset, within a 10 minute limit). At
merge time it requires a mergeable PR, a pinned head commit and the main-branch merge lock, and it
refuses when a completed CI check shows a real failure. It does not wait for checks that are
still pending; the full suite runs on main afterwards. The setting carries an exit rule: if
repair PRs exceed 25% of merged PRs over 24 hours, lanes return to the strict gate, which waits
for every required check.

**Sol**
One of the alternative enforced PR reviewers: a GPT model driven through the Codex CLI on a
ChatGPT subscription seat (`just sol-review <PR>`). Its review is recognized by the posting login
plus a `<!-- sol-review v1 sha=... -->` marker (`scripts/review_sol.py`, `scripts/review_coverage.py`).

**Canon ladder, rung**
The six-step capability ladder from AutoPlay to AutoDJ in the AutoDJ canon document
(an internal file, "The ladder: AutoPlay to AutoDJ"). Rung 0
starts the next track; rung 1 is a timed crossfade; rung 2 a structure-aware beatmatched blend;
rung 3 a styled transition chosen per pair; rung 4 re-arranges the tracks; rung 5 is
intent-driven AutoDJ. Open DJ's AutoPlay is at rung 1.

**Try-er**
A one-click way to audition a transition candidate on the user's own tracks. Defined in full
under "Choosers and evaluation" above; not on main as of Tue 27 Oct 2026.

**PERFPROBE**
The requirement prefix for the shell comparison probe (`.planning/REQUIREMENTS.md`, "Shell
Comparison Probe (PERFPROBE)"): an opt-in in-page frame probe turned on by `?perfprobe=1` or
localStorage `mdt.perfProbe` (PERFPROBE-01, `apps/webui/frontend/src/lib/rb/frame-probe.ts`), and
the Electron shell turning it on from `OPENDJ_PERF_PROBE=1` (PERFPROBE-02). It measures frame time
the same way in Electron, Tauri and a browser tab.

**NAE-26**
The requirement (shipped Fri 9 Oct 2026, `.planning/REQUIREMENTS.md`) that an output xrun does not
stop the Rust audio engine: on `--clock device` an `Xrun` stream error is counted and logged to
stderr, and the stream plays on; every other stream error still ends the audio side.
