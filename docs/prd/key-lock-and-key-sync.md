# Key lock and key sync (PRD)

Status: Parity for key lock; Partial for key sync, as of Tue 27 Oct 2026. Area map: an internal file. Code: apps/webui/frontend/src/lib/rb/stretch-adapter.ts, apps/webui/frontend/src/lib/rb/audio-engine.svelte.ts, apps/webui/frontend/src/lib/player/key/camelot.ts, apps/analysis/backends/.
Requirements: NAE-10, DECKUX-34, STRETCH-01, SETSTUB-03, PLAY-03, META-01, NATIVE-01..13 (key lane); proposed: PRD-KEY-01..PRD-KEY-05, not yet allocated.

## 1. Problem and user

Harmonic mixing is two jobs. Key lock (Master Tempo) keeps a track's key when its tempo moves, so a 124 BPM record can sit under a 128 BPM one without sounding detuned. Key sync and pitch shift move a track's key on purpose so two records clash less. The user is a DJ who already tags in Mixed In Key and plays by Camelot number; agents planning a set need the same transposition as a command.

## 2. What the field ships

- rekordbox 7: MASTER TEMPO per deck; a key shift function with KEY SYNC to the other decks, semitone up and down, and a KEY SHIFT pad mode offering -12 to +12 and KEY RESET (Instruction Manual 7.2.8, pp. 117, 164-165).
- Mixxx 2.5: keylock; minus and plus key buttons that move one semitone (10 cents on right-click); a MATCH button that picks a harmonically compatible key when both decks have a detected key (manual.mixxx.org/2.5, "User Interface", Track Information Display; "DJing with Mixxx", 12.5).
- VirtualDJ: Master Tempo; Smart Key Match within one semitone by clicking the KEY text, with an option allowing up to two semitones (virtualdj.com/manuals/virtualdj/interface/decks/trackinfo.html and deckbasics.html).
- Serato DJ Pro: keylock, with Key Sync and Key Shift through the Pitch 'n Time DJ expansion (support.serato.com controller quickstart guides).
- djay Pro: key lock and Match key, the master deck deciding key match (help.algoriddim.com; djay Pro Mac shortcuts).
- Traktor Pro 4: key lock, plus a Key Lock (Persist Key) control to hold a set key after a tempo change (Traktor Pro 4 manual, native-instruments.com).
- Mixed In Key 11 Pro: a Pitch Shift feature that changes a track's key and suggests mashups matching the shifted key (mixedinkey.com/pro).

## 3. What Open DJ has today

- Key lock: Master Tempo is key-preserving time-stretch through a pinned `signalsmith-stretch` 1.3.2 AudioWorklet with a local pnpm patch (apps/webui/frontend/package.json:82; apps/webui/frontend/patches/signalsmith-stretch@1.3.2.patch), excluded from Vite prebundling (an internal file, trap T3). Worklet timeouts and processor errors are terminal (docs/architecture.md, "Audio graph"). `setMasterTempo` schedules the change through the acknowledged transport (apps/webui/frontend/src/lib/rb/audio-engine.svelte.ts:3973-3990). The Rust engine runs the same library (NAE-10). Stretch quality is gated by a same-commit quality table (STRETCH-01; ops/quality/stretch/report.md, generated Wed 19 Aug 2026).
- The engine forces Master Tempo on at every load, so a "Master Tempo on new decks" preference cannot exist yet (SETSTUB-03, not built).
- Pitch slider: the gap list of Mon 31 Aug 2026 called it missing; that is stale. A vertical centered-zero pitch fader with 8, 16 and WIDE ranges drives `setTempoRatio` and `setPitchRange` (apps/webui/frontend/src/lib/components/rb/deck/PitchFader.svelte:1-5, mounted at apps/webui/frontend/src/lib/components/rb/Deck.svelte:542; apps/webui/frontend/src/lib/player/constants.ts:20-22). What is missing is a key control finer than one-semitone arrows.
- Key nudge: the deck header key badge has semitone down and up arrows (apps/webui/frontend/src/lib/components/rb/deck/DeckHeader.svelte:5, :53), bounded to -12..+12 (apps/webui/frontend/src/lib/player/key/camelot.ts:158-163). A nudge disarms KEY SYNC (audio-engine.svelte.ts:4018-4027). There is no direct "set +3" control; the KEY SHIFT pad mode is listed as not built (apps/webui/frontend/src/lib/rb/pad-mode-catalog.ts:15).
- Key sync: built in PR #237 (merged Wed 22 Jul 2026). `deriveKeySyncNudge` picks the smallest manual shift that lands the follower within one Camelot step of the master's audible key (camelot.ts:236-270); KEY SYNC is a follow that tracks master reassignment, track swap and master key nudges (DECKUX-34, shipped Mon 5 Oct 2026; audio-engine.svelte.ts:4029-4049). A production-module tone test proves the computed shift reaches the scheduled Signalsmith path (apps/webui/frontend/tests/e2e/performance-controls.spec.ts:2727). The headed real-library audible check named in PARITY-TODO.md (L section, KEY SYNC) is still open.
- Key detection confidence: the analysis backends write `key_confidence` (apps/analysis/backends/own_key.py:120-124; apps/analysis/backends/mik.py:83), but this review did not find it under apps/webui, so the deck and browser show a key with no confidence and KEY SYNC trusts any parseable key.
- Agent parity: `master_tempo`, `key_nudge`, `key_sync`, `tempo` and `pitch_range` are typed commands (apps/webui/frontend/src/lib/rb/performance-ipc.svelte.ts:225 onward).

## 4. The gap and why it matters

1. Key sync acceptance is open. The math and the DSP path are tested separately; nobody has heard it on real tracks end to end. Until then the capability index row stays Partial.
2. No semitone pitch shift as a first-class control. Mixed In Key users plan a set as "play this one +2"; today that is two arrow clicks with no target readout and no persistence per track.
3. No key confidence. A wrong key with KEY SYNC on transposes a track into a clash, and the DJ cannot see that the key was a guess.
4. Master Tempo cannot be turned off by default for DJs who want vinyl-style pitch.

## 5. Requirements

1. PRD-KEY-01: KEY SYNC passes a headed real-library audible check: two keyed tracks, sync on, the follower's measured pitch shift equals the planned shift within 10 cents.
2. PRD-KEY-02: A pitch shift control per deck: choose a target offset from -12 to +12 semitones directly (pad mode and a menu on the key badge), with the shifted Camelot key shown beside the original.
3. PRD-KEY-03: Per-track default key offset stored with the track (the MIK-style "play this +2"), applied on load and shown on the badge; PLAY-03's play-order key overrides use the same field.
4. PRD-KEY-04: Key confidence reaches the deck and browser; KEY SYNC refuses, with a reason, when either key is below a confidence floor, and the badge marks low-confidence keys.
5. PRD-KEY-05: Master Tempo on load becomes a real preference (closes SETSTUB-03).
6. Agent-native parity: pitch shift target, per-track offset and the confidence floor are typed commands or `ui-prefs` fields with query reads, on HTTP and the CLI, on both engines.
7. Fail-fast: an unparseable or unknown key makes KEY SYNC and pitch shift inert with a tooltip; a stretch worklet failure stays terminal and visible, never a silent fall back to varispeed.

## 6. Non-goals

Formant-preserving vocal shifting; key detection model work (analysis PRD); fractional-semitone tuning in the UI beyond what Mixxx's 10-cent nudge offers; automatic key changes inside automix without an explicit plan.

## 7. Quality signal

- Hygiene, mimicked from the reference: shifted pitch within 10 cents of target (YIN on a tone fixture, as the existing tone e2e measures); key lock holds pitch within 5 cents across the WIDE range; stretch artifacts measured by the STRETCH-01 table (log-spectral distance, onset recovery within 12 ms) and never quoted without it.
- Taste, calibrated against the maintainer's ratings: how far a shift may go before it sounds wrong. VirtualDJ's Smart Key Match defaults to one semitone; a blind A/B at +1, +2 and +3 semitones on his library sets the warning threshold.
- Key confidence: agreement between our key and MIK's on the tracks both analyzed, reported against an honest denominator (tracks with audio present).

Veto conditions: KEY SYNC moving a follower further from the master than no shift; a shift that lands the wrong octave; any change of pitch when Master Tempo is on and only tempo moved; a confidence shown for a track that was never analyzed.

## 8. Dependencies and sequencing

Needs the transport and master election (performance-rig.md) and key analysis with confidence (analysis PRD; mixed-in-key import). Sequence: the audible KEY SYNC check first (closes the Partial), then confidence surfacing, then the pitch shift control and per-track offset, then the Master Tempo preference.

## 9. Open decisions

1. Should KEY SYNC default to off on new decks? Recommendation: yes. Beat Sync and Quantize default on, but a transposition the DJ did not ask for is the costliest surprise.
2. Store the per-track key offset in Open DJ's own store or as a playlist-entry field? Recommendation: both, playlist entry overriding track, so a set can transpose one play without changing the track.
3. Confidence floor source: our own key lane or MIK when present? Recommendation: whichever produced the key shown, with the source named on the badge.

## 10. Sources

- rekordbox 7.2.8 Instruction Manual, cdn.rekordbox.com/files/20251202174516/rekordbox7.2.8_manual_EN.pdf, pp. 117, 164-165; PAD EDITOR guide, cdn.rekordbox.com/files/20251202174704/rekordbox7.2.8_pad_editor_operation_guide_EN.pdf.
- Mixxx 2.5 manual, manual.mixxx.org/2.5/en/chapters/user_interface and /chapters/djing_with_mixxx.
- VirtualDJ manual, virtualdj.com/manuals/virtualdj/interface/decks/trackinfo.html.
- Serato controller quickstart guides, support.serato.com.
- djay Pro, help.algoriddim.com/user-manual/djay-ios/dj-tools/key-lock.
- Traktor Pro 4 manual, native-instruments.com/fileadmin/ni_media/downloads/manuals/traktor/Traktor-Pro-4-Manual-English-170724.pdf.
- Mixed In Key Pro, mixedinkey.com/pro.
- Repo: PARITY-TODO.md (L section, Partial table); an internal file; an internal file; .planning/REQUIREMENTS.md.
