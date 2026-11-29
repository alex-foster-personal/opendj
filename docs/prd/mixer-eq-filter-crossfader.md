# Mixer: EQ, filter, crossfader, gain (PRD)

Status: Partial as of Tue 27 Oct 2026; no isolator kill, one crossfader curve, no auto-gain, headphone cue built but not proven in the packaged app. Area map: an internal file. Code: apps/webui/frontend/src/lib/rb/deck-channel-graph.ts, apps/webui/frontend/src/lib/player/constants.ts, apps/webui/frontend/src/lib/player/headphones.ts, apps/webui/frontend/src/lib/components/rb/mixer/.
Requirements: MIXUX-01, MIXUX-02 (v2), MIXUX-05 (v2), MIXUX-08, MIXUX-12, NAE-02, LATENCY-01, METERCAL-01..05, NATIVE-07, CUEOUT-01..18, CUEOUT-22..28 (no CUEOUT-19 to 21 exist), IOPIN-12, PVCUE-01; proposed: PRD-MIX-01..PRD-MIX-05, not yet allocated.

## 1. Problem and user

The mixer is where a transition happens: the bass swap, the filter sweep out, the level match between a quiet old record and a loud new one, and the headphone pre-listen of the next track. The user is any DJ doing a blend, and any agent planning one.

## 2. What the field ships

- rekordbox 7: an EQ/ISOLATOR switch for the HIGH, MID and LOW controls, with DJM-900NXS and DJM-900NXS2 EQ characteristics in EQ mode; clicking a band name turns that band off (Instruction Manual 7.2.8, p. 167). A CROSSFADER Curve preference (p. 141). AUTO GAIN loads a per-track attenuation (p. 117).
- Mixxx 2.5: three isolator-style mixing EQs (Bessel4 LV-Mix, Bessel8 LV-Mix, Linkwitz-Riley) with full kill, default crossovers at 246 Hz and 2.5 kHz, a selectable Quick Effect per deck, and a crossfader curve setting (manual.mixxx.org/2.5, Preferences, "Mixer"). Kill switches latch on click; ReplayGain normalizes loudness by default; PFL to a configured headphone output (manual.mixxx.org/2.5, "User Interface").
- VirtualDJ: by default the EQ knobs do not fully cut; a "Full Kill" option widens each band to its neighbor so three kills give silence (virtualdj.com/manuals/virtualdj/appendix/optionslist.html).
- Traktor Pro 4: several EQ and filter models styled on hardware mixers (native-instruments.com/products/traktor-pro); its auto-gain and isolator wording is unconfirmed.

## 3. What Open DJ has today

- Per channel: TRIM, then a three-band EQ, then FILTER, CUE send, channel fader and crossfader gain (apps/webui/frontend/src/lib/rb/deck-channel-graph.ts:56-107). The EQ is a 250 Hz `lowshelf`, a 1.2 kHz `peaking` bell at Q 1.0 and a 5 kHz `highshelf` (apps/webui/frontend/src/lib/player/constants.ts:24-27). The knob law is piecewise linear in dB from -26 dB at full counterclockwise through flat at center to +6 dB (constants.ts:29-40).
- The kill problem: a shelf filter at -26 dB attenuates its band by 26 dB at most and leaks across the crossover, and the mid bell cuts only around 1.2 kHz. A full-counterclockwise LOW is a deep cut, not a kill, so a bass swap leaves two kicks audible under each other. Stem mode is the exception: with stems loaded and stem EQ mode on, knob 0 is true silence for that stem (constants.ts:43-51, `stemLinearFromKnob`; command `stem_eq_mode`).
- FILTER (MIXUX-01): one lowpass for counterclockwise and one highpass for clockwise, Butterworth Q 0.707, exponential in Hz (linear in octaves), a 2% dry dead zone, LP floor 130 Hz and HP ceiling 6.3 kHz so full travel never reaches silence (apps/webui/frontend/src/lib/rb/audio-engine-guards.ts:229-253; constants.ts:71-76). This is law L2 with the endpoints recommended by an internal file (TL;DR and section 5.1), but with one 12 dB/octave biquad per side rather than the 24 dB/octave structure the research specified, and with no resonance or onset taper (MIXUX-05, v2).
- Crossfader: equal-power cosine law with A, B and THRU assignment (apps/webui/frontend/src/lib/rb/audio-engine.svelte.ts:982-986). The curve selector offers "magic" only; "bass swap" and "linear" are disabled and the setting refuses anything else (apps/webui/frontend/src/lib/components/rb/mixer/CrossfadeCurveSelect.svelte:5-9; apps/webui/frontend/src/lib/settings/apply.ts:490-492). Channel faders are linear gain (NAE-02).
- TRIM is 0 to 2x linear amplitude (constants.ts:31-32). There is no auto-gain: integrated loudness exists in the analysis record as `loudness_lufs` (NATIVE-07), but this review found no frontend code that applies it to TRIM.
- Headphone cue bus: per-channel CUE, MIX and LEVEL, practice mode, split-cable mode, a second output via `AudioContext.setSinkId`, and a mic-based delay calibration (apps/webui/frontend/src/lib/player/headphones.ts:8, :358-413; apps/webui/frontend/src/lib/components/rb/mixer/HeadphoneCluster.svelte:1-4; CUEOUT-01, CUEOUT-02). The feature gap list of Mon 31 Aug 2026 called this "not started"; that line is stale. Still open: two-device cue inside the packaged macOS app (CUEOUT-22, built, awaiting Mac hands), the packaged app's missing microphone capability (CUEOUT-14), Bluetooth cue latency (CUEOUT-12) and a booth output (CUEOUT-13).
- Agent parity: `trim`, `eq`, `filter`, `fader`, `crossfader`, `assign`, `channel_cue` and the `headphone_*` family are typed commands (apps/webui/frontend/src/lib/rb/performance-ipc.svelte.ts:225 onward), and the Rust engine shares the same laws (NAE-02; apps/audio-engine/src/engine.rs:491-499).

## 4. The gap and why it matters

1. No kill. The bass swap is the single most common house and techno transition, and a -26 dB shelf does not do it cleanly. Every reference product offers an isolator or full-kill mode.
2. One crossfader curve. Scratch DJs need a sharp cut, blend DJs a smooth curve; the "bass swap" curve is advertised in the selector but disabled.
3. No auto-gain. A DJ mixing a 2004 master into a 2024 master rides TRIM by ear every transition; the loudness number is already measured.
4. Filter character is the textbook law. Whether it reaches the maintainer's "sweet spot" is calibration-pending in the research doc.
5. Headphone cue is unproven in the installed app, which is what a stranger runs.

## 5. Requirements

1. PRD-MIX-01: An EQ/ISOLATOR mode per mixer. In isolator mode each band is a crossover split (low, mid, high summing to unity at center, bit-exact or within 0.1 dB) and full counterclockwise is a kill of at least 60 dB in that band. EQ mode keeps today's law.
2. PRD-MIX-02: Latching kill buttons per band, in both modes, as typed commands.
3. PRD-MIX-03: Crossfader curves "smooth" (equal-power, today's), "sharp cut" with an adjustable slope, and "linear"; channel fader curve selectable between linear and a logarithmic taper. Disabled options stay inert with the PARITY-TODO title until built.
4. PRD-MIX-04: Auto-gain. On load, TRIM is set from `loudness_lufs` toward a target loudness (default -14 LUFS, a setting), shown on the knob, never above 2x; a track with no loudness record keeps unity and says so.
5. PRD-MIX-05: The filter moves to the researched structure (two sections per side, 24 dB/octave) once the maintainer's calibration fixes the constants, keeping the dead zone and the no-silence floor.
6. Agent-native parity: every new mode, curve, kill and the auto-gain target is a `PerformanceCommand` or `ui-prefs` field with a query read, on HTTP and the CLI, on both engines.
7. Fail-fast: an EQ mode or curve the active engine cannot honor refuses by name (as COLORFX-09 does for color FX in Rust mode); headphone selection failures stay loud, never a silent fall back to the main output.

## 6. Non-goals

Per-band EQ frequency editing; DJM emulation by name; a main-output EQ; booth output (CUEOUT-13).

## 7. Quality signal

Mostly hygiene, mimicked from Mixxx's isolator EQs and the rekordbox ISOLATOR mode, plus one taste-carrying layer:

- Kill depth: at least 60 dB attenuation of a pink-noise band at full counterclockwise, measured offline on the shipped graph.
- Center null: output within 0.1 dB of input from 20 Hz to 16 kHz at every knob's center (filter-taper-laws.md test T3).
- Crossfader: equal-power curve sums within 0.5 dB across travel; sharp cut reaches -60 dB within the set slope.
- Auto-gain: post-trim integrated loudness within 1 LU of target on the fixture set.
- Taste, calibrated against the maintainer's ratings: filter sweep range and feel, using filter-taper-laws.md tests T1 (full-travel drop, proposed -12 to -18 dB) and T2 (LP and HP drops within 3 dB), with the thresholds locked from a blind A/B round.

Veto conditions: any mode that changes the sound at center; a kill that leaks a kick audibly; auto-gain that clips the master meter; an unbuilt curve that silently plays as another.

## 8. Dependencies and sequencing

Auto-gain depends on loudness coverage (analysis PRD). Isolator EQ must land in both the Web Audio and Rust engines (NAE-02 keeps their laws identical). Effects (effects.md) share the FILTER knob slot. Sequence: isolator and kills, then auto-gain, then curves, then the filter rework after calibration.

## 9. Open decisions

1. Default EQ mode for new installs: EQ or ISOLATOR? Recommendation: ISOLATOR, because the bass swap is the dominant use and today's shelf cannot do it; keep EQ one click away.
2. Auto-gain default on or off? Recommendation: on, matching Mixxx's ReplayGain default, with a visible indicator and a per-track override.
3. Run the DJM filter sweep measurement (filter-taper-laws.md, open measurement M1) before PRD-MIX-05? Recommendation: yes, in the same sitting as the A/B calibration, since the rig already exists.

## 10. Sources

- rekordbox 7.2.8 Instruction Manual, cdn.rekordbox.com/files/20251202174516/rekordbox7.2.8_manual_EN.pdf, pp. 117, 141, 167.
- Mixxx 2.5 manual, manual.mixxx.org/2.5/en/chapters/preferences/mixer and /chapters/user_interface.
- VirtualDJ options list, virtualdj.com/manuals/virtualdj/appendix/optionslist.html.
- Traktor Pro 4 product page, native-instruments.com/products/traktor-pro.
- Repo: an internal file; docs/architecture.md ("Audio graph"); PARITY-TODO.md; an internal file; .planning/REQUIREMENTS.md.
