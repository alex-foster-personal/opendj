# Hot cues and loops (PRD)

Status: Partial as of Tue 27 Oct 2026; slip covers loops only, loop roll missing, memory cues read-only. Area map: an internal file. Code: apps/webui/frontend/src/lib/components/rb/deck/, apps/webui/frontend/src/lib/rb/, apps/shared/state/cue_store.py.
Requirements: CUES-01, DECKUX-01, DECKUX-04, DECKUX-05, DECKUX-07, DECKUX-08, DECKUX-10, DECKUX-29, SEEK-GRID-01..02, LATENCY-01, PARITY-10, PLAY-11; proposed: PRD-CUE-01..PRD-CUE-05, not yet allocated.

## 1. Problem and user

Hot cues, memory cues and loops are how a DJ navigates a track mid-set: jump to the drop, hold a four-beat loop while the next track comes in, stutter a vocal and land back in time. The user is a DJ arriving with a rekordbox or Serato library full of cues and expecting pads, rolls and slip to behave as they do there. Agents need the same actions to build transitions.

## 2. What the field ships

- rekordbox 7: hot cues A to H per track, saved by clicking an empty slot, plus memory cues; CUE analysis can set up to 16 hot cues and 10 memory cues (Instruction Manual 7.2.8, pp. 41, 98). Auto Beat Loop with halve and double (p. 97). Slip mode applies to hot-cue hold, scratch, pause, auto and manual loops, and reverse (p. 161). Pad modes include HOT CUE, PAD FX, SLICER, BEAT LOOP, BEAT JUMP and KEY SHIFT (p. 123 onward); the slicer has a ROLL length (p. 198).
- Mixxx 2.5: up to 36 hotcues per deck; left-click beatloop, right-click a rolling loop; halve and double from 1/32 up to 64 bars; slip covers loops, reverse and scratching, with a Censor variant of reverse (manual.mixxx.org/2.5, "User Interface", Loop Controls and Deck Options).
- VirtualDJ: slip makes hot cues, loops and scratching temporary; Loop Roll returns to where the track would have been (virtualdj.com/manuals/virtualdj, "Basic Controls" and the options list).
- Serato DJ Pro: loop roll as a pad mode that exits on release; slip with a configurable release period (support.serato.com, "DJ Preferences" and controller quickstart guides).
- Traktor Pro 4: Flux Mode, a virtual playhead that keeps running through cue jumps and loops (Traktor Pro 4 manual, native-instruments.com).

## 3. What Open DJ has today

- Hot cues A to H (apps/webui/frontend/src/lib/rb/hot-cue-types.ts:9) in `HotCueBank.svelte`: populated slot jumps, empty slot saves the playhead, the x clears, typing renames (apps/webui/frontend/src/lib/components/rb/deck/HotCueBank.svelte:3-11; DECKUX-01). Auto-cue proposals render in empty pads as dashed proposals (DECKUX-15 in PARITY-TODO.md).
- Cues live in Open DJ's own store for every track, seeded from rekordbox on first edit, and never written back to `djmdCue` (CUES-01; apps/shared/state/cue_store.py). Kind 9 to 11 slot mapping stays unverified and unexposed (PARITY-TODO.md, Partial table). Issue #182 closed as A-H SAVE shipped; Kind 9-11 mapping and audible jump remain #263 / #4069. D-H `djmdCue.Kind` integers are unproven (#4069; `cue_kind.KIND_BY_SLOT`, probe an internal file).
- Memory cues are read and drawn on the strip waveform (apps/webui/frontend/src/lib/components/rb/deck/StripWaveform.svelte:99); pause stores the single CUE point (apps/webui/frontend/src/lib/components/rb/deck/TransportCluster.svelte:60). This review found no command to add, name or delete a stored memory cue.
- Beat loops: exact PQTZ loops from 1 to 512 beats with halve and double and a 4-choice interval grid (apps/webui/frontend/src/lib/components/rb/deck/LoopCluster.svelte:1-17; apps/webui/frontend/src/lib/rb/loop-interval-view.svelte.ts:27-28); loops shift with beat jump (DECKUX-29); SAFE loops (DECKUX-10).
- Slip: a real hidden playhead that advances through an engaged loop, honors tempo changes inside the loop, and resumes through the acknowledged schedule (apps/webui/frontend/src/lib/rb/audio-engine.svelte.ts:1804-1850, :3992-4016; apps/webui/frontend/src/lib/player/transport/slip-anchor.ts:31). The JOG panel says so: "engage a loop to keep a hidden playhead advancing" (apps/webui/frontend/src/lib/components/rb/deck/JogDial.svelte:175-185). It does not cover hot-cue hold, pause, reverse or scratch.
- Loop roll: the pad-mode menu lists "Beat Loop / Roll" as not built (apps/webui/frontend/src/lib/rb/pad-mode-catalog.ts:11); Beat Jump, Pad FX and Key Shift pad modes are also unbuilt there.
- Agent parity: `hot_cue_trigger`, `hot_cue_save`, `hot_cue_clear`, `hot_cue_restore`, `loop`, `beat_loop`, `beat_jump`, `safety_loop_*` and `slip` are typed commands (apps/webui/frontend/src/lib/rb/performance-ipc.svelte.ts:259, :286).

The capability index rows (Hot cues "Partial", Looping "Parity", Slip "Planned") are partly stale: slip is built for loops.

## 4. The gap and why it matters

1. Loop roll is missing. It is the most common pad performance in every reference product and the cheapest to build on top of the existing slip anchor: a roll is a beat loop with slip forced on for the duration of a hold.
2. Slip is loop-only. Hot-cue hold and reverse with slip are what let a DJ stutter and land back on the phrase.
3. The hot-cue bank layout gap is unsettled. PARITY-TODO.md still lists the wide 2x4 pad layout as the verify round's one critical, while the component header already describes a 2-column by 4-row layout of wide rows; the maintainer noted on Mon 31 Aug 2026 that the hollow look may only show on very thin displays. Unconfirmed either way.
4. Memory cues cannot be created or edited in Open DJ, so a DJ who prepares in Open DJ loses them.
5. Strip loop chips are display-only and not tied to live loop state (PARITY-TODO.md, Partial table).

## 5. Requirements

1. PRD-CUE-01: Loop roll. Holding a roll pad engages a quantized beat loop of 1/32 to 4 beats with slip forced on; release resumes at the hidden playhead within one output quantum of where it would have been.
2. PRD-CUE-02: Slip extends to hot-cue hold (play from the cue while held, return on release) and to reverse when reverse lands.
3. PRD-CUE-03: Memory cues are created, named, colored and deleted from the deck, stored in the CUES-01 store, and shown in the strip.
4. PRD-CUE-04: The hot-cue bank is measured at 1280x800 and at the narrowest supported width, and the layout gap is closed or the PARITY-TODO item is struck with the screenshot as evidence.
5. PRD-CUE-05: Strip loop chips read the live loop state.
6. Agent-native parity: roll, slip-hold, memory-cue edits and pad-mode selection are `PerformanceCommand` members with query fields, reachable over HTTP and the CLI.
7. Fail-fast: a roll or loop on a deck with no real grid refuses with a reason; an unbuilt pad mode stays labeled "not-built-yet" and does nothing; a save with no loaded track is inert with a tooltip.

## 6. Non-goals

Writing cues back into rekordbox's database (library PRD owns explicit write-back); the sampler; slicer and sequencer modes; more than eight hot cues per track in this round.

## 7. Quality signal

Hygiene, mimicked from rekordbox and Mixxx semantics, plus one taste item:

- Hot-cue jump and roll engage at or under 30 ms p99 press-to-audible (LATENCY-01).
- Slip return error: the resumed position matches the hidden playhead projection within 1 ms across tempo changes during the loop (testable from the presentation timeline).
- Roll lengths are exact grid fractions: zero frames of error against the PQTZ beat at engage and release.
- Taste, calibrated against the maintainer's ratings: the bank layout, judged from two or three screenshot variants at 1280x800.

Veto conditions: a roll that leaves the deck off-phase after release; slip that returns to the loop start instead of the hidden playhead; a cue write that touches a vendor database; an empty pad that fires a write which 404s.

## 8. Dependencies and sequencing

Needs the performance-rig transport and quantize (performance-rig.md). Roll shares the pad surface with the effects Pad FX mode (effects.md) and the controllers PRD for hardware pads. Sequence: roll first (small, high value), then slip on hot-cue hold, then memory-cue editing, then layout.

## 9. Open decisions

1. Build roll as a pad mode or as a held modifier on the loop cluster? Recommendation: pad mode, matching rekordbox and Serato, with the loop cluster's right-click as a second entry the way Mixxx does it.
2. Should slip apply to hot-cue presses by default once armed? Recommendation: hold only, as rekordbox does; a tap stays a normal jump.
3. Memory cues: unlimited, or capped at 10 for export? Recommendation: unlimited in the store, capped only at export with a stated truncation.

## 10. Sources

- rekordbox 7.2.8 Instruction Manual, cdn.rekordbox.com/files/20251202174516/rekordbox7.2.8_manual_EN.pdf, pp. 41, 97, 98, 123, 161, 198.
- Mixxx 2.5 manual, manual.mixxx.org/2.5/en/chapters/user_interface.
- VirtualDJ manual, virtualdj.com/manuals/virtualdj/interface/decks/deckbasics.html and virtualdj.com/manuals/virtualdj/appendix/optionslist.html.
- Serato, support.serato.com/hc/en-us/articles/223363407-DJ-Preferences.
- Traktor Pro 4 manual, native-instruments.com/fileadmin/ni_media/downloads/manuals/traktor/Traktor-Pro-4-Manual-English-170724.pdf.
- Repo: PARITY-TODO.md; an internal file; an internal file; .planning/REQUIREMENTS.md.
