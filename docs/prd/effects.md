# Effects (PRD)

Status: Partly built as of Mon 9 Nov 2026: the per-channel color FX (FILTER, SPACE, ECHO) is on main since the Mon 2 Nov 2026 port; beat FX exist only on branches. Area map: an internal file. Code (main): apps/webui/frontend/src/lib/rb/deck-channel-graph.ts, apps/webui/frontend/src/lib/rb/color-fx-graph.ts, apps/webui/frontend/src/lib/rb/color-fx.ts, apps/webui/frontend/src/lib/rb/color-fx.svelte.ts; (branches): `af--color-fx--rack` (PR #492), `af--b2b-link` (PRs #6653 and #6666).
Requirements: MIXUX-01 (shipped FILTER), MIXUX-02 (v2), MIXUX-05 (v2), NAE-04; color FX on main: COLORFX-01, 02, 04, 05, 08, 09, 10, 8341 (code on main, ledger boxes still open), COLORFX-10320, 15, 16 (shipped); on `af--b2b-link` only: COLORFX-03, 06, 07 (render checks, CPU row, A/B page), BEATFX-01..05; proposed: PRD-FX-01..PRD-FX-05, not yet allocated.

## 1. Problem and user

Effects are how a DJ covers a weak transition, builds tension and leaves a track gracefully: an echo out on the last bar, a reverb wash, a brake into the next record. The user is a DJ who expects at least a filter, echo, delay, reverb, flanger, phaser, roll, brake and backspin. Agents need effects as plan controls so an automix transition can end on an echo out rather than a fader cut.

## 2. What the field ships

- rekordbox 7: four effect modes, BEAT FX, SOUND COLOR FX, Release FX and MERGE FX, plus PAD FX with two banks of 16 presets; BEAT FX includes ECHO and REVERB with beat-timed parameters; Release FX cancels BEAT FX with a smooth transition (Instruction Manual 7.2.8, pp. 176-182).
- Mixxx 2.5: four effect units (two shown by default), each chaining up to three effects, including Echo and Reverb, and a per-deck Quick Effect knob (manual.mixxx.org/2.5, "Effects"; "User Interface").
- Serato DJ Pro: two DJ-FX units, and a Pad FX mode whose controller guides list Echo, Flanger, Reverb, Repeater, Echo Out, Backspin, Braker and Rollout (support.serato.com controller quickstart guides).
- djay Pro: Echo and Brake as Automix transition styles, plus per-deck FX slots (djay Pro Mac manual, download.algoriddim.com).
- Traktor Pro 4: FX units and Mixer FX; NI lists 43 effects for Pro 4 (native-instruments.com/products/traktor-pro).

## 3. What Open DJ has today

On main (Mon 9 Nov 2026):

- The color knob plays FILTER, SPACE (reverb) or ECHO (beat-synced) per channel, ported from `af--b2b-link` on Mon 2 Nov 2026 (COLORFX-01 onward): FILTER is the channel's lowpass and highpass pair (apps/webui/frontend/src/lib/rb/deck-channel-graph.ts), SPACE and ECHO are native Web Audio nodes spliced beside it on first use (apps/webui/frontend/src/lib/rb/color-fx-graph.ts), with the knob law and targets in apps/webui/frontend/src/lib/rb/color-fx.ts and the live state and `color_fx` command in apps/webui/frontend/src/lib/rb/color-fx.svelte.ts. A stale comment in apps/webui/frontend/src/lib/rb/mixer-horizontal-wheel.ts:15 still says the dial is not built; the wheel prefs adjust FILTER only. No beat FX on main.
- Placement (COLORFX-10754): the color send sits after the deck's stem sum and after EQ and FILTER, as a pre-fader insert. SPACE and ECHO tap the channel color bus and return only into the channel's cue and fader, so the phones hear the effect, the channel fader cuts the wet tail with it (DJM-A9 behaviour, an internal file section 3), and a muted stem sends nothing new while the loop rings on. There is no per-stem color send. Open question: the DJM-A9 diagram puts color FX before EQ; Open DJ keeps it post-EQ for now. Pinned by apps/webui/frontend/tests/unit/color-fx-placement.test.mjs and apps/webui/frontend/tests/e2e/color-fx-placement-render.spec.ts, so a move changes those tests on purpose.

On branches (checked with `gh pr view` on Tue 27 Oct 2026):

- PR #492, `af--color-fx--rack`, OPEN, last updated Sun 11 Oct 2026, +15,576/-100 across 60 files: a 7-kernel Sound Color FX rack (FILTER, SWEEP, NOISE, CRUSH, SPACE, DUB ECHO, PITCH) on a per-deck COLOR dial. The gap list of Mon 31 Aug 2026 recorded it as CI green and blocked on the maintainer's ear check plus one taste ruling on resonance linked to the dial. MIXUX-02 and MIXUX-05 moved to v2 gated on it.
- PR #6653, MERGED Wed 14 Oct 2026, into `af--b2b-link`, not main: SPACE (reverb) and beat-synced ECHO on the channel color knob as native Web Audio nodes (ADR-0135 on that branch), with a typed `color_fx {deck, effect?, echo_beats?, value?}` command on the dispatcher, HTTP and the `opendj` CLI, a bit-exact dry center detent, locked render checks (SPACE RT60 2.6 s, ECHO first repeat within 2 ms) and a blind A/B page for the maintainer (COLORFX-01..07); its color FX was ported to main on Mon 2 Nov 2026.
- PR #6666, MERGED Wed 14 Oct 2026, into `af--b2b-link`: idle SPACE detaches its convolver, Rust engine mode refuses SPACE and ECHO by name (COLORFX-08, COLORFX-09); ported to main on Mon 2 Nov 2026.
- `af--b2b-link` also carries BEATFX-01..05, a master-bus beat FX rack with delay, echo, reverb and roll behind the `fx.beat_rack` flag, off by default, all unchecked. The branch is 1,291 commits ahead of main and 476 behind, last commit Tue 20 Oct 2026; this review found no open PR from it to main.

Agent planning: the Rust offline renderer accepts timed ramps on crossfader, master volume, trim, EQ, filter, fader and tempo only (apps/audio-engine/src/engine.rs:491-499; plan format in apps/audio-engine/src/plan.rs; NAE-04). There is no effect target, so a plan cannot express an echo out.

## 4. The gap and why it matters

1. Main has no effect a DJ would call an effect. Two complete implementations sit on branches that have not reached main by different routes, and they overlap: #492's DUB ECHO and SPACE kernels against #6653's ECHO and SPACE nodes.
2. No transport effects: brake, backspin and roll exist nowhere, not even on branches (BEATFX roll is master-bus and flagged off).
3. No echo out. Automix and the transitions try-er need a way to leave a track on a tail, and today the only exits are fader and filter.
4. Effects are not plan controls, so agents and offline scoring cannot reason about them, and the Rust engine refuses them.

## 5. Requirements

1. PRD-FX-01: Choose one color FX line and land it on main: per-channel FILTER, SPACE and ECHO on the color knob, center detent bit-exact dry, tails ring out on return to center.
2. PRD-FX-02: A beat FX unit per deck pair (or master, by decision) offering echo, delay, reverb, flanger, phaser and roll, with beat divisions from the deck's effective tempo and a wet/dry level.
3. PRD-FX-03: Transport effects brake and backspin, quantized to the beat, ending in a stopped deck with the transport clock invariant intact.
4. PRD-FX-04: Echo out: one command that engages a beat echo on a deck, lets the source fall away at the next bar and leaves the tail on the master, usable from automix.
5. PRD-FX-05: Effects are plan controls: the offline render plan accepts effect selection and knob ramps for every effect in 1 to 4, and the Rust engine implements them or refuses by name.
6. Agent-native parity: every effect selection, parameter and on/off is a typed `PerformanceCommand` with a mirrored query field, on HTTP and the `opendj` CLI.
7. Fail-fast: an effect with no tempo source (ECHO on a deck with no BPM) is inert and says why; an engine that cannot run an effect refuses rather than playing dry; no effect allocates per render quantum.

## 6. Non-goals

Third-party plug-in hosting (VST, AU); video or lighting effects; a sampler (sampler PRD); stem-scoped effects (stems PRD) in this round.

## 7. Quality signal

Two layers, kept separate:

- Hygiene, mimicked from the reference products and locked as render checks (the COLORFX-03 suite is the template): center detent maximum absolute difference exactly 0; no NaN, infinity or subnormal samples; echo repeat timing within 2 ms of the beat division; tail below -90 dB by 12 s (no runaway); effect-switch click ratio at or under 1.5; CPU per channel recorded in an internal file.
- Taste, calibrated against the maintainer's ratings: reverb length and level, echo feedback and default division, flanger and phaser depth, using the blind A/B page pattern from COLORFX-07, with thresholds locked per experiment round.

Veto conditions: a tail cut when the knob returns to center; an audible click on effect switch; a dry signal that changes at the detent; echo out that drifts off the beat; an effect that plays in one engine and silently passes dry in the other.

## 8. Dependencies and sequencing

Needs the mixer FILTER slot (mixer-eq-filter-crossfader.md) and the transport for brake and backspin (performance-rig.md). Echo out feeds automix and transitions. Sequence: decide the color FX line and land it, then echo out, then the beat FX unit, then transport effects, then plan controls in the Rust engine.

## 9. Open decisions

1. Which color FX line goes to main: #492's 7-kernel rack or #6653/#6666's native-node FILTER, SPACE and ECHO? Recommendation: the native-node line, cherry-picked onto main as its own PR; it is smaller, already has agent parity and render checks, and #492's extra kernels can follow one at a time against the same tests.
2. Beat FX on the master bus or per deck? Recommendation: per deck pair, like a DJM's channel select, because echo out on one deck while the other plays clean is the use case.
3. Does `af--b2b-link` merge to main, or is it mined for parts? Recommendation: mine it. At 1,291 commits ahead with no open PR, a wholesale merge is not reviewable; land the effects as scoped PRs.

## 10. Sources

- rekordbox 7.2.8 Instruction Manual, cdn.rekordbox.com/files/20251202174516/rekordbox7.2.8_manual_EN.pdf, pp. 176-182.
- Mixxx 2.5 manual, manual.mixxx.org/2.5/en/chapters/effects and /chapters/user_interface.
- Serato controller quickstart guides, support.serato.com (for example the Pioneer DJ DDJ-FLX4 guide).
- djay Pro Mac manual, download.algoriddim.com/manual/djay-pro-mac-manual-loqual.pdf.
- Traktor Pro 4 product page, native-instruments.com/products/traktor-pro.
- GitHub: PRs #492, #6653, #6666 (state read Tue 27 Oct 2026).
- Repo: an internal file; an internal file; .planning/REQUIREMENTS.md (main and `af--b2b-link`).
