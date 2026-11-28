/**
 * FILTER fast-turn metrics (issue #10012, spec fx-fanout-20261108/06-filter.md
 * section 6 feature C): what a knob flick delivers by the time the hand stops.
 *
 * A flick is a staircase of knob steps (UI events arrive once a frame). From the
 * steps this module rebuilds the corner the graph schedules, frame by frame, with
 * the same laws `glideCorner` uses ('hz': the `setTargetAtTime` one-pole on Hz;
 * 'octave': chained `octaveGlideCurve`s), then reads:
 * - span delivered: share (%) of the start-to-end corner travel, in octaves,
 *   covered at gesture end;
 * - time to within a semitone of the end corner, after gesture end;
 * - residual tone level: a single-bin DFT of a rendered tone channel, in dB re
 *   the tone's input amplitude.
 * Pure: no DOM, no AudioContext, so it runs in node and in the render page alike.
 *
 * Proof: tests/unit/filter-fast-turn.render.test.mjs (Chromium renders the corner it schedules).
 * [if] the 'hz' timeline departs from the corner Chromium renders by over 0.01 octave [then ⛔️]
 * [if] a 400 ms flick delivers no more span than a 60 ms one [then ⛔️]
 * [if] a 400 ms HP flick leaves the 100 Hz tone above -6 dB [then ⛔️]
 */
import type { FilterGlideDomain } from '$lib/player/constants';
import { colorFxTargets } from '$lib/rb/color-fx';
import { octaveGlideCurve } from '$lib/rb/filter-glide';

export type FilterFlickSide = 'hp' | 'lp';

/** One knob event: the frame it lands on and the knob value. */
export interface KnobStep {
	frame: number;
	knob: number;
}

/** Octaves inside which the corner counts as at its end corner. */
export const SEMITONE_OCT = 1 / 12;
/** Floor of `toneLevelDb`, dB. */
export const TONE_FLOOR_DB = -200;

/** The FILTER corner the side's biquad is driven to at `knob`. */
export function cornerTargetHz(side: FilterFlickSide, knob: number): number {
	const f = colorFxTargets('filter', knob, false).filter;
	return side === 'hp' ? f.hpHz : f.lpHz;
}

/** Corner Hz per frame from `startHz`, retargeted at each step in `domain` with time constant `tauS`. */
export function cornerTimeline(
	steps: readonly KnobStep[],
	side: FilterFlickSide,
	domain: FilterGlideDomain,
	startHz: number,
	frames: number,
	sampleRate: number,
	tauS: number
): Float64Array {
	const out = new Float64Array(frames);
	const sorted = [...steps].sort((a, b) => a.frame - b.frame);
	let value = startHz;
	let next = 0;
	let target = startHz;
	let curve: Float64Array | null = null;
	let curveStart = 0;
	const decay = Math.exp(-1 / (tauS * sampleRate));
	for (let f = 0; f < frames; f++) {
		while (next < sorted.length && sorted[next].frame === f) {
			target = cornerTargetHz(side, sorted[next].knob);
			if (domain === 'octave') {
				curve = octaveGlideCurve(value, target, sampleRate, tauS);
				curveStart = f;
			}
			next++;
		}
		if (domain === 'hz') {
			out[f] = value;
			value = target + (value - target) * decay;
		} else if (domain === 'octave') {
			out[f] = curve === null ? value : curve[Math.min(f - curveStart, curve.length - 1)];
			value = curve === null ? value : curve[Math.min(f + 1 - curveStart, curve.length - 1)];
		} else {
			const _exhaustive: never = domain;
			throw new Error(`Unhandled filter glide domain: ${String(_exhaustive)}`);
		}
	}
	return out;
}

/** Share (%) of the octave travel from `startHz` to `endHz` the corner has covered at `frame`. */
export function spanDeliveredPct(
	timeline: Float64Array,
	startHz: number,
	endHz: number,
	frame: number
): number {
	return (100 * Math.log2(timeline[frame] / startHz)) / Math.log2(endHz / startHz);
}

/** Seconds after `fromFrame` until the corner is within a semitone of `endHz` and stays there; 0 when already. */
export function timeToSemitoneSec(
	timeline: Float64Array,
	endHz: number,
	fromFrame: number,
	sampleRate: number
): number {
	let lastOutside = fromFrame - 1;
	for (let f = fromFrame; f < timeline.length; f++)
		if (Math.abs(Math.log2(timeline[f] / endHz)) > SEMITONE_OCT) lastOutside = f;
	if (lastOutside === timeline.length - 1)
		throw new RangeError(`corner never settles within a semitone of ${endHz} Hz`);
	return (lastOutside + 1 - fromFrame) / sampleRate;
}

/** Level (dB re `amplitude`) of the `hz` component of `channel` over [fromSec, fromSec + windowSec). */
export function toneLevelDb(
	channel: Float32Array,
	hz: number,
	fromSec: number,
	windowSec: number,
	sampleRate: number,
	amplitude: number
): number {
	const start = Math.round(fromSec * sampleRate);
	const n = Math.round(windowSec * sampleRate);
	if (start < 0 || start + n > channel.length)
		throw new RangeError(`tone window ${fromSec}+${windowSec}s is outside the render`);
	let [re, im] = [0, 0];
	for (let i = 0; i < n; i++) {
		const w = (2 * Math.PI * hz * i) / sampleRate;
		re += channel[start + i] * Math.cos(w);
		im -= channel[start + i] * Math.sin(w);
	}
	const level = (2 * Math.hypot(re, im)) / n / amplitude;
	return level === 0 ? TONE_FLOOR_DB : Math.max(TONE_FLOOR_DB, 20 * Math.log10(level));
}
