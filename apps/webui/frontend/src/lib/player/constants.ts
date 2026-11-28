/**
 * Player DSP constants.
 *
 * Extracted verbatim from audio-engine.svelte.ts (T4 S1). Values are the
 * contract: an EQ frequency, a smoothing time-constant or a schedule safety
 * margin changed here changes what the DJ hears, and Web Audio will not tell
 * you. Nothing in this module imports from the player, so it is a leaf.
 */

import type { DeckId } from '$lib/rb/deck-slots';
import type { EngineDeckId, ShadowDeckId } from '$lib/rb/deck-id';
import { ENGINE_DECK_IDS, SHADOW_DECK_IDS } from '$lib/rb/deck-id';
// Re-exported beside DECK_IDS so a policy module that validates deck ids takes
// ONE dependency for the pair. deck-slots.ts sits exactly at its
// frontend.max_fan_in allowance and a type-only import counts against it like
// any other, which is what pushes a would-be importer into redefining the
// type locally - a second source of truth for how many decks exist.
export type { DeckId, EngineDeckId, ShadowDeckId };
export { ENGINE_DECK_IDS, SHADOW_DECK_IDS };

/** Live performance surface channels only; shadow slots 5-8 are engine-only. */
export const DECK_IDS: readonly DeckId[] = [1, 2, 3, 4] as const;

/** Pitch fader range in percent; 100 renders as WIDE in the jog readout.
 *  Same set and cycle order as the rekordbox TEMPO range button (mimicked). */
export type PitchRange = 6 | 10 | 16 | 100;
export const PITCH_RANGES: readonly PitchRange[] = [6, 10, 16, 100] as const;

/** The range the range button steps to from `current`, wrapping WIDE back to 6. */
export function nextPitchRangeInCycle(current: PitchRange): PitchRange {
	const index = PITCH_RANGES.indexOf(current);
	if (index < 0) throw new RangeError(`nextPitchRangeInCycle: invalid range ${current}`);
	return PITCH_RANGES[(index + 1) % PITCH_RANGES.length];
}

/** Read a stored pitch range. The retired 8% range loads as 10 (the smallest
 *  current range that still holds every tempo an 8 could hold); a current
 *  range passes through; anything else is null so the caller refuses it. */
export function migrateStoredPitchRange(raw: unknown): PitchRange | null {
	if (raw === 8) return 10;
	return PITCH_RANGES.find((range) => range === raw) ?? null;
}

/** Clamp a tempo ratio into `1 +- range/100`, keeping its sign. */
export function clampRatioToPitchRange(ratio: number, range: PitchRange): number {
	const limit = range / 100;
	return 1 + Math.min(limit, Math.max(-limit, ratio - 1));
}

/** Channel EQ corner set id (issue #10127); the setting `eq_voicing`. */
export type EqVoicing = 'current' | 'djm';
export interface EqVoicingSet {
	lowHz: number;
	midHz: number;
	highHz: number;
	midQ: number;
}
/** Channel EQ corner sets (issue #10127). `current` is the original voicing and the default;
 * `djm` uses the requested reference corners (LOW 70 Hz, MID 1 kHz, HI 13 kHz),
 * not the manual's gain-range measurement frequencies or a measured hardware response.
 * Both share the gain law below and the mid Q.
 * Pinned with odj-audio by apps/audio-engine/tests/fixtures/eq-voicings.json. */
export const EQ_VOICINGS: Readonly<Record<EqVoicing, Readonly<EqVoicingSet>>> = {
	current: { lowHz: 250, midHz: 1200, highHz: 5000, midQ: 1.0 },
	djm: { lowHz: 70, midHz: 1000, highHz: 13000, midQ: 1.0 }
};
export const EQ_VOICING_IDS: readonly EqVoicing[] = ['current', 'djm'] as const;
export const EQ_VOICING_DEFAULT: EqVoicing = 'current';
/** Whether `value` names a corner set. */
export function isEqVoicing(value: unknown): value is EqVoicing {
	return typeof value === 'string' && (EQ_VOICING_IDS as readonly string[]).includes(value);
}
// The mic channel and the sampler keep the `current` corners (not channel EQ).
export const EQ_FREQ_LOW_HZ = EQ_VOICINGS.current.lowHz;
export const EQ_FREQ_MID_HZ = EQ_VOICINGS.current.midHz;
export const EQ_FREQ_HIGH_HZ = EQ_VOICINGS.current.highHz;
export const EQ_MID_Q = EQ_VOICINGS.current.midQ;
/** Knob 0 -> full cut (DJ-mixer style deep cut), knob 1 -> gentle boost. */
export const EQ_MIN_DB = -26;
export const EQ_MAX_DB = 6;
/** TRIM knob 0..1 maps linearly to 0..2x amplitude (0.5 = unity): the top of the +6 dB range.
 * The range-aware law (+6 or +9 dB, issue #10108) lives in rb/trim-law.ts. */
export const TRIM_MAX_GAIN = 2;
/** Every newly loaded deck starts 6 dB below unity, matching AutoDJ's renderer. */
export const DECK_DEFAULT_PRE_GAIN_DB = -6;
export const DECK_DEFAULT_PRE_GAIN = 10 ** (DECK_DEFAULT_PRE_GAIN_DB / 20) / TRIM_MAX_GAIN;

/** 0 -> EQ_MIN_DB, 0.5 -> 0 dB (flat), 1 -> EQ_MAX_DB. Piecewise linear.
 * Lives beside the constants it derives from (file-size ratchet moved this
 * out of audio-engine.svelte.ts; this module is still a leaf, since both
 * inputs are defined above). */
export function eqDbFromKnob(value: number): number {
	if (value <= 0.5) return EQ_MIN_DB * (1 - value * 2);
	return EQ_MAX_DB * (value * 2 - 1);
}

/** STEM-mode EQ-knob law.
 *  0 -> 0 (kill), 0.5 -> 1 (unity), 1 -> 10^(EQ_MAX_DB/20) (+6 dB, same as EQ).
 *  Below center is linear kill-to-unity so full CCW is silent (eqDbFromKnob(0)
 *  is only -26 dB, which would leak). */
export function stemLinearFromKnob(value: number): number {
	assertUnitRange('stemLinearFromKnob', value);
	if (value <= 0.5) return value * 2;
	return 10 ** (eqDbFromKnob(value) / 20);
}

/** Throws unless `value` is a finite number in the closed 0..1 unit range,
 * the shape every mixer knob (trim/eq/filter/fader/crossfader/headphone) is
 * defined over. */
export function assertUnitRange(name: string, value: number): void {
	if (!Number.isFinite(value) || value < 0 || value > 1) {
		throw new RangeError(`${name} must be within 0..1, got ${value}`);
	}
}
/**
 * FILTER knob law: one BiquadFilterNode per side (lowpass for CCW, highpass
 * for CW), swept exponential-in-Hz (== linear-in-octaves, the L2 law from
 * `private-path-redacted` section 1/6). Endpoints are that
 * doc's recommended constants, chosen so full travel never reaches silence
 * (LP floor keeps kick/sub, HP ceiling keeps hats/air) -- doc section on
 * calibration finding 4. This is the mechanism only: one fixed Q
 * (`FILTER_Q_DB`, a mild corner bump, not a flat Butterworth), no
 * resonance/onset-taper character shaping, which is MIXUX-05 and needs
 * the maintainer's ear calibration before it is built. The law is pinned for both
 * engines by `apps/audio-engine/tests/fixtures/filter-law.json` (#9791).
 */
export const FILTER_DEADZONE_FRAC = 0.02;
export const FILTER_LP_CEILING_HZ = 20000;
export const FILTER_LP_FLOOR_HZ = 130;
export const FILTER_HP_FLOOR_HZ = 30;
export const FILTER_HP_CEILING_HZ = 6300;
/**
 * Q of the FILTER biquads in dB: Web Audio reads lowpass/highpass Q as
 * 20 log10 of linear Q, so 0.707 dB is linear Q 1.085, a +1.74 dB peak just
 * inside the corner (+0.71 dB at it). Mirrored in `mixer.rs` (#9791).
 */
export const FILTER_Q_DB = 0.707;
/**
 * FXFILT-09 (issue #10010): FILTER slope per side, 12 dB/oct (one biquad, the
 * shipped graph) or 24 (a second section at the same corner, `filter-slope.ts`).
 * The slope pair is calibrated in #9830; mirrored in `apps/audio-engine/src/mixer.rs`.
 * FXFILT-02 owns resonance (#9826): it moves the first section's Q only, and the
 * second section's Q never carries it.
 */
export type FilterSlopeDbOct = 12 | 24;
export const FILTER_SLOPE_DB_OCT: FilterSlopeDbOct = 12;
/** Q of the second section in dB: Web Audio reads it as 20 log10 of linear Q, so this is 1/sqrt(2), a flat Butterworth. */
export const FILTER_SECOND_SECTION_Q_DB = -3.010299956639812;
/**
 * Domain the FILTER corner glides in on a knob move: 'hz' (shipped, a one-pole
 * on the frequency) or 'octave' (a one-pole on log2 of it, so LP and HP glide
 * symmetrically). The choice is calibration round filter-6 (MIXUX-05); mirrored
 * in `apps/audio-engine/src/mixer.rs`. It is the default of the dev-only
 * `variant_filter_glide_domain` (#10081), which the web engine reads live; the
 * Rust engine keeps this value.
 */
export type FilterGlideDomain = 'hz' | 'octave';
export const FILTER_GLIDE_DOMAIN: FilterGlideDomain = 'hz';
/** Time constant of the FILTER corner glide, either domain; the default of the dev-only
 * `variant_filter_glide_time` (#10081), web engine only. */
export const FILTER_GLIDE_S = 0.01;
/** Smoothing time-constant for AudioParam changes (anti-zipper). */
export const PARAM_SMOOTH_S = 0.01;
/**
 * BEAT-SYNC ALIGNMENT margin, on top of the slower deck processor's reported
 * latency. It buys the coordinator room to plan several decks against ONE
 * shared context time and have every processor acknowledge before that time
 * arrives: a follower that misses the common instant is audibly out of phase,
 * not merely late. 100ms is sized for that multi-deck handshake.
 *
 * It is NOT the generic "do not schedule in the past" guard. Charging it to a
 * single-deck play/pause put ~100ms between the maintainer's click and the sound
 * (LATENCY-01 budget is 30ms p99), which is what
 * `TRANSPORT_IMMEDIATE_SAFETY_S` below exists to fix. Sync pays for sync;
 * plain transport does not.
 */
export const SYNC_SCHEDULE_SAFETY_S = 0.1;
/**
 * IMMEDIATE (Class A) transport not-in-the-past guard: the smallest margin that
 * keeps a scheduled change strictly ahead of the render quantum, once the deck's
 * own reported output latency has already been added by the caller.
 *
 * 8ms is about three 128-frame render quanta at 48kHz (~2.7ms each), and still
 * three at 44.1kHz (~2.9ms each), so the processor reliably receives the change
 * before it renders the block it lands in, while the margin itself stays inside
 * the LATENCY-01 30ms p99 budget. Nothing here aligns two decks - anything that
 * must agree on a shared instant passes `SYNC_SCHEDULE_SAFETY_S` explicitly.
 *
 * Name and value are shared verbatim with the sister rebuild lane's fix: one
 * concept, one name, so the two lanes cannot diverge on it.
 */
export const TRANSPORT_IMMEDIATE_SAFETY_S = 0.008;
/**
 * ONSET RAMP of a Signalsmith stretch processor, as a fraction of its STFT
 * block length. This is what an immediate transport schedule must lead by, and
 * round 2 replaced the processor's self-report with it.
 *
 * It is deliberately NOT that self-report. `latency()` reports the LIVE-INPUT
 * latency, and our decks are never in live-input mode: they play from loaded
 * buffers, on a worklet path that re-seeks the algorithm every render quantum
 * and so compensates the whole term itself. Measured: given enough lead, audio
 * arrives EXACTLY when scheduled with no trace of the reported 120ms, so
 * leading by 120ms was paying for a delay that does not exist.
 *
 * What a short lead actually costs is a SOFT START - the output ramps up rather
 * than arriving square. Measured offline at 44100Hz, lateness to 90 percent of
 * steady-state RMS is a straight line of slope -1 down to a floor:
 *
 *     lateness(lead) = max(0, RAMP - lead),   RAMP ~= 0.37 x blockMs
 *
 * fitted across six block sizes: 120 -> 43.4ms (0.36x), 60 -> 21.9ms (0.37x),
 * 40 -> 14.9ms (0.37x), 30 -> 11.4ms (0.38x), 20 -> 7.9ms (0.40x), 10 -> 3.8ms
 * (0.38x). The 90 percent point is used rather than the 50 percent point
 * (0.21x) because a start that has only reached half level is still audibly
 * soft.
 *
 * The value is 0.39 and NOT the 0.37 mean of that fit, which is the correction
 * the implementation-time verification bought. The lead has to COVER the ramp,
 * so the right constant is the largest knee observed, not the average one -
 * fitting the mean leaves the biggest block sitting just below its own knee.
 * Measured directly on the knee, same apparatus, reproducible bit-for-bit
 * across runs (lateness to 90 percent, against each block's own long-lead
 * baseline):
 *
 *   block 120: lead 44.4ms (0.37x) -> 4.53ms late;  46.8ms (0.39x) -> -0.04ms
 *   block  60: lead 22.2ms (0.37x) -> 0.00ms late;  23.4ms (0.39x) -> -0.04ms
 *   block  30: lead 11.1ms (0.37x) -> 1.39ms late;  11.7ms (0.39x) ->  0.48ms
 *   block  20: lead  7.4ms (0.37x) -> 0.94ms late;   7.8ms (0.39x) ->  1.36ms
 *
 * (long-lead baselines, i.e. the measurement noise floor: 0.96ms at block 120,
 * 1.41ms at 60, 1.54ms at 30, 1.25ms at 20.) At 0.39 every block is at or
 * inside its own baseline; at 0.37 the shipped 120ms block is 4.5ms soft, which
 * is the one place it mattered. The extra 2.4ms of lead is cheap against
 * removing 4.5ms of audible softness: what a DJ hears is the onset.
 *
 * `latency()` equals the block length exactly for this processor, so the ramp
 * is derivable from the number every deck already caches. Above the knee the
 * lead buys nothing measurable - lead 46.8ms and lead 128ms are indistinguish-
 * able at the shipped block - which is why charging the full self-report to a
 * plain play/pause was ~73ms of dead weight.
 *
 * Apparatus, the per-block sweep, the knee sweep and the falsification checks:
 * `private-path-redacted`.
 */
export const PROCESSOR_ONSET_RAMP_FACTOR = 0.39;
/**
 * `AudioContext` construction options, in ONE named place.
 *
 * Deliberately EMPTY, and that is a measured decision rather than an omission.
 * The spec default for `latencyHint` is already `'interactive'`, so passing the
 * category buys nothing (measured identical to unset). A NUMERIC hint does move
 * the device floor, but neither monotonically nor safely: Chrome honours the
 * hint UPWARD too, so 0.02 made `outputLatency` WORSE (48.0ms against 32.0ms
 * unset), and the only real win - 0.002, giving 2.9/24.0ms against 5.8/32.0ms -
 * shrinks the output buffer and so raises underrun probability under four decks
 * of worklets. A mid-set dropout costs more than the ~11ms it buys. Full probe
 * table: `private-path-redacted`, appendix.
 *
 * It is a named constant rather than a bare `new AudioContext()` because every
 * shipping DJ application (rekordbox, Serato, Traktor) exposes a user-facing
 * buffer/latency setting, and this is the single seam such a control would
 * write to. Building that control is NOT in scope here; not foreclosing it is.
 */
export const AUDIO_CONTEXT_OPTIONS: Readonly<AudioContextOptions> = Object.freeze({});
export const ANALYSER_FFT_SIZE = 4096;
export const CONTEXT_WAIT_POLL_MS = 25;
export const CONTEXT_WAIT_STALL_TIMEOUT_MS = 500;
export const HEADPHONE_OPERATION_TIMEOUT_MS = 5_000;

/** Mixxx Head Delay contract (CUEOUT-03). Inclusive. */
export const HEAD_DELAY_MAX_MS = 500;

export function assertHeadDelayMs(value: unknown): asserts value is number {
	if (typeof value !== 'number' || !Number.isFinite(value) || value < 0 || value > HEAD_DELAY_MAX_MS) {
		throw new RangeError(`head delay must be a finite number within 0..${HEAD_DELAY_MAX_MS}, got ${String(value)}`);
	}
}

export function headDelaySeconds(ms: number): number {
	assertHeadDelayMs(ms);
	return ms / 1000;
}

/** Room (MASTER) delay contract (CUEOUT-14). Inclusive. Bluetooth phones run
 * 500-1000 ms behind the room; 1500 leaves headroom without letting a typo
 * park the room seconds late. The DelayNode itself is a 2 s line. */
export const MASTER_DELAY_MAX_MS = 1500;

export function assertMasterDelayMs(value: unknown): asserts value is number {
	if (typeof value !== 'number' || !Number.isFinite(value) || value < 0 || value > MASTER_DELAY_MAX_MS) {
		throw new RangeError(`master delay must be a finite number within 0..${MASTER_DELAY_MAX_MS}, got ${String(value)}`);
	}
}

export function masterDelaySeconds(ms: number): number {
	assertMasterDelayMs(ms);
	return ms / 1000;
}

/** Legal `HeadphoneState.output_mode` values. Lives in this leaf (not
 * headphones.ts) so the alignment policy module can validate a mode without
 * importing the monitor graph it is itself imported by. */
export const HEADPHONE_OUTPUT_MODES = ['practice', 'two_outputs', 'split_cable'] as const;
export type HeadphoneOutputMode = (typeof HEADPHONE_OUTPUT_MODES)[number];

export function assertHeadphoneOutputMode(mode: unknown): asserts mode is HeadphoneOutputMode {
	if (!HEADPHONE_OUTPUT_MODES.includes(mode as HeadphoneOutputMode)) {
		throw new TypeError(
			`headphone output_mode must be practice, two_outputs, or split_cable; got ${String(mode)}`
		);
	}
}

/** How a measured cue/master offset is split between HEAD DELAY and the room
 * delay (CUEOUT-14). `headphones_only` is the Mixxx / Serato / rekordbox
 * behaviour; `delay_all` also delays the room; `hybrid` (default) delays the
 * phones when they are ahead and the room when they are behind. */
export const HEADPHONE_ALIGNMENT_MODES = ['headphones_only', 'delay_all', 'hybrid'] as const;
export type HeadphoneAlignmentMode = (typeof HEADPHONE_ALIGNMENT_MODES)[number];

export function assertHeadphoneAlignmentMode(mode: unknown): asserts mode is HeadphoneAlignmentMode {
	if (!HEADPHONE_ALIGNMENT_MODES.includes(mode as HeadphoneAlignmentMode)) {
		throw new TypeError(
			`headphone alignment_mode must be headphones_only, delay_all, or hybrid; got ${String(mode)}`
		);
	}
}
