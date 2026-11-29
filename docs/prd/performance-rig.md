# Performance rig (PRD)

Status: Partial as of Tue 27 Oct 2026: transport, cues and tempo match the reference products, but LATENCY-01 (30 ms audible) is not shown on real hardware (an internal decision record, "What the measurements say") and the Web Audio phase lock pauses in a hidden tab (section 4); Beat Sync is different by design. Area map: an internal file (engine-core.md for the daemon chassis only). Code: apps/webui/frontend/src/lib/rb/, apps/webui/frontend/src/lib/player/, apps/audio-engine/.
Requirements: LATENCY-01, LATENCY-02, LATENCY-05, LATENCY-06, DECKUX-31, DECKUX-39, SETSTUB-02, SETSTUB-03, BEATSYNC-GRID-01..03, BEATSYNC-JITTER-01..05, NAE-15, NAE-19, PARITY-10, SEEK-GRID-01..02, ANIM-CLOCK-02..03; proposed: PRD-RIG-01..PRD-RIG-04, not yet allocated.

## 1. Problem and user

A working DJ needs four decks that play, cue, seek and tempo-match the instant they are touched, and that never lie about where the music is. The user is a club or home DJ switching from rekordbox or Serato, plus the agents that drive the same rig through the typed dispatcher. If the transport or sync is untrustworthy, nothing layered above it (loops, automix, recording) is worth building.

## 2. What the field ships

- rekordbox 7: per-deck BEAT SYNC against a chosen MASTER deck, with manual equal, double or half of the master BPM through the x1, x2 and x1/2 buttons; 2-deck and 4-deck layouts in PERFORMANCE mode (Instruction Manual 7.2.8, "Using the beat sync function" and "Synchronizing at doubled or halved BPM", pp. 162-163; layout switch p. 123).
- Mixxx 2.5: Sync Lock that needs no leader assignment, can lock a track to one at double its BPM, and only aligns beat phase when QUANTIZE is on; soft leader handover (manual.mixxx.org/2.5, "DJing with Mixxx", sections 12.3 and 12.4). A 4 DECKS skin toggle exists (manual.mixxx.org/2.5, "User Interface").
- djay Pro: a choice between tempo-only sync and beat sync that aligns to the downbeat (Algoriddim iOS manual, download.algoriddim.com).
- Traktor Pro 4: SYNC matches tempo and beats from its beatgrid analysis (native-instruments.com Traktor Pro 4 manual, "Basic Usage Tutorials").

This review found no reference product that documents preserving bar position (beat 1 of the bar onto beat 1) as a sync rule; rekordbox's fold is a manual button, not an automatic fallback.

## 3. What Open DJ has today

- Four decks around a central mixer, with a 2-deck (LESS) and 4-deck (MORE) toggle shared by the top bar button and Cmd/Ctrl+2 and +4 (DECKUX-31; docs/architecture.md "Layout").
- Transport clock invariant: public `position_ms`, `audible` and `transport_pending` come from `getOutputTimestamp()` plus acknowledged schedule revisions; `AudioContext.currentTime` only plans work (apps/webui/frontend/src/lib/player/transport/presentation.ts:7-27; docs/architecture.md "The transport clock invariant"). The Rust engine extrapolates only between acknowledged reports (apps/webui/frontend/src/lib/audio-engine/client.ts, `predictPositionMs`).
- Quantize: cue, seek and loop snap to the real PQTZ grid (apps/webui/frontend/src/lib/player/transport/loops.ts:137 `quantizedPositionMs`, :360 `quantizedSeekDecisionMs`); Q is on at every boot and load, and only a user turns it off (DECKUX-39).
- Beat Sync: an explicit `SyncMode = 'beat' | 'bar'` (apps/webui/frontend/src/lib/rb/beat-sync-math.ts:40). `BAR` prefers an exact lock that keeps PQTZ beat numbers 1->1 through 4->4; when only a 0.5x or 2x fold fits the pitch range it takes the fold, searches every follower beat number because the bar count is already given up, and warns in orange (beat-sync-math.ts:380-433). `BEAT` opts out of bar semantics with no warning. Master election is pure (apps/webui/frontend/src/lib/rb/master-election.ts:98); the follower plan is `computeFollowerSyncPlan` (beat-sync-math.ts:1164). Continuous phase lock trims a drifting follower by at most 0.3% (NAE-19, BEATSYNC-JITTER-01..05).
- Pitch fader with 8, 16 and WIDE ranges (apps/webui/frontend/src/lib/player/constants.ts:20-22; apps/webui/frontend/src/lib/components/rb/deck/PitchFader.svelte:1-5).
- Agent parity: every deck control is a member of `PerformanceCommand` (apps/webui/frontend/src/lib/rb/performance-ipc.svelte.ts:225), reachable over HTTP through the AGENT-03 order hand-off (apps/webui/server/routes/commands.py:37) and the `opendj` CLI (pyproject.toml:156).
- Locally imported tracks get an own beatgrid, so quantize, loops and sync work without rekordbox (PARITY-10).

## 4. The gap and why it matters

1. Beat Sync is different by design. `BAR` is stricter than any reference product (it keeps phrase alignment, which matters for automix and pairings) and also more forgiving (it folds rather than refuse). Parity in the narrow sense would mean a manual x1/x2/x1/2 control like rekordbox's; today the fold is automatic and only the warning tells the DJ.
2. The Web Audio phase lock rides `requestAnimationFrame`, so it pauses while the tab is hidden and catches up on return (PARITY-TODO.md, Partial table, "Beat Sync continuous phase lock"). Real-device audibility of the 0.3% trims is unverified.
3. TopBar controls (master mute, drawer state) still write straight to the engine rather than through the dispatcher (PARITY-TODO.md, S list; issue #2853).
4. "Master Tempo on new decks" cannot be a preference: the engine forces key lock on at every load (SETSTUB-03, not built).
5. Long sessions keep acknowledged presentation-timeline entries that should be pruned (PARITY-TODO.md, S list).

## 5. Requirements

1. PRD-RIG-01: Public transport state comes only from the output presentation clock plus acknowledged revisions, on both engines; a check fails the build if any public field reads `currentTime` directly.
2. `BAR` keeps an exact bar-number lock whenever the pitch range allows one; it folds to 0.5x or 2x only when no exact lock fits, always with the orange warning; it refuses loudly only when no candidate fits the range.
3. `BEAT` stays an explicit opt-in per deck and per agent command; there is no hidden default switch between modes.
4. PRD-RIG-02: A manual tempo-multiple override (x1, x2, x1/2) on a synced follower, so a DJ can choose the fold rekordbox's way; the override is a typed command and is shown in the deck header.
5. PRD-RIG-03: The phase lock keeps running with the tab hidden, driven from the audio clock rather than the frame loop, or the deck says it is paused.
6. Agent-native parity: every rig control (load, play, cue, seek, tempo, pitch range, quantize, sync mode, master, layout) is a `PerformanceCommand` with a query field, reachable from HTTP and the CLI; the TopBar debt above is closed.
7. Fail-fast: a deck with no real grid refuses sync, quantize and beat loops with a reason; no grid is invented; a control with no data source renders inert with the `not implemented - see PARITY-TODO` tooltip.
8. PRD-RIG-04: Master Tempo default on new decks becomes a real preference once the load site reads it (closes SETSTUB-03).

## 6. Non-goals

DVS and timecode; video decks; more than four decks; a sampler deck (sampler PRD); hardware controller mapping (controllers PRD).

## 7. Quality signal

Hygiene, mimicked from the reference products and the repo's own instruments, not taste-calibrated:

- Press-to-audible for Class A controls at or under 30 ms p99 (LATENCY-01), measured by `input_to_output_ms` on rows that include the measured device floor (`press-audible.ts`); the field is omitted rather than understated when base or output latency is unavailable. Visual and synchronous apply feedback at or under 16 ms, measured by `press_to_apply_ms` (`press-stamp.ts`, mixer-apply). Today transport scheduling emits `input_to_output_ms`; mixer Class A controls (EQ, filter, faders, crossfader, stem mutes) emit only `press_to_apply_ms`, so those rows alone cannot certify the 30 ms audible budget.
- Synced-deck phase error: p95 under 5 ms over 4 minutes on the real uneven-grid fixture, with re-joins under 1 per minute (BEATSYNC-JITTER-05 measured a median of 0.9).
- Bar preservation: 100% of tempo-matched `BAR` joins land on the same beat number, across all four beat numbers (the headed suite already covers this).

Veto conditions: any public position derived from `currentTime`; a fold without the warning; a sync that succeeds on an invented grid; a follower tempo outside base x (1 +- 0.3%) during lock (BEATSYNC-GRID-03).

## 8. Dependencies and sequencing

Analysis (own beatgrid quality, analysis PRD) bounds sync quality. Hot cues and loops, key lock, automix and recording all sit on this transport. Sequence: close the TopBar dispatcher debt, then the hidden-tab lock, then the manual multiple override.

## 9. Open decisions

1. Keep `BAR` as the default? Recommendation: yes. It is the reason pairings and automix land on phrase boundaries, and the fold-with-warning removes the old dead-button failure.
2. Add the manual x1/x2/x1/2 override? Recommendation: yes, as an override on top of `BAR`, not a third mode, so rekordbox muscle memory works without weakening the default.
3. Hidden-tab lock: move it to the audio clock, or show a paused state? Recommendation: move it; a set played from a background window is a real case, and a paused lock drifts audibly.

## 10. Sources

- rekordbox 7.2.8 Instruction Manual, cdn.rekordbox.com/files/20251202174516/rekordbox7.2.8_manual_EN.pdf, pp. 162-163.
- Mixxx 2.5 manual, manual.mixxx.org/2.5/en/chapters/djing_with_mixxx (12.3, 12.4) and /chapters/user_interface.
- djay iOS manual, download.algoriddim.com/manual/djay-ios-ipad-manual-loqual.pdf.
- Traktor Pro 4 manual, docs.native-instruments.com/online-guides/traktor-pro-manual/en/basic-usage-tutorials.
- Repo: docs/architecture.md; PARITY-TODO.md; an internal file (Beat sync row); .planning/REQUIREMENTS.md.
