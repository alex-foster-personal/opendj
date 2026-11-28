/**
 * PERFMODE-16526: the master deck's handover to the light player, as pure
 * policy (the fade law and the clock mapping). The engine and the light
 * player wire it; this module touches no audio node.
 *
 * Mimicked, no review round (private-path-redacted): the
 * outgoing source keeps playing under a short crossfade, as Engine DJ's
 * Playlist Deck continuous play does, over 40 ms. Both sides carry the SAME
 * audio, aligned, so the law is equal GAIN (Pro Tools' choice for
 * phase-coherent material): the gains sum to 1 and the output is the track.
 * An equal-power law adds the aligned copies to +3 dB at the midpoint, which
 * the click test measured as a 34% step over the track's own largest.
 */

/** Length of the equal-gain crossfade from the Gig master to the light player. */
export const HANDOVER_FADE_MS = 40;
/** How far ahead of now the handover instant is scheduled, so both contexts can reach it. */
export const HANDOVER_LEAD_MS = 60;
/** Points per fade curve (setValueCurveAtTime interpolates between them). */
export const HANDOVER_CURVE_POINTS = 64;

/** One context's output timestamp: the context time being heard at a performance.now() instant. */
export interface OutputStamp {
	contextTime: number;
	performanceTime: number;
}

/** Raised-cosine halves over `points`, so out + in = 1 at every point, with no slope jump at either end. */
export function equalGainCurves(points: number = HANDOVER_CURVE_POINTS): {
	fadeOut: Float32Array;
	fadeIn: Float32Array;
} {
	if (!Number.isInteger(points) || points < 2) {
		throw new RangeError(`equalGainCurves needs 2 or more points, got ${points}`);
	}
	const fadeOut = new Float32Array(points);
	const fadeIn = new Float32Array(points);
	for (let i = 0; i < points; i += 1) {
		const phase = (i / (points - 1)) * Math.PI;
		fadeOut[i] = 0.5 * (1 + Math.cos(phase));
		fadeIn[i] = 1 - fadeOut[i];
	}
	return { fadeOut, fadeIn };
}

/** A context's output timestamp, or a named error when the context cannot give one yet. */
export function readOutputStamp(label: string, stamp: Partial<OutputStamp>): OutputStamp {
	const { contextTime, performanceTime } = stamp;
	if (
		typeof contextTime !== 'number' ||
		typeof performanceTime !== 'number' ||
		!Number.isFinite(contextTime) ||
		!Number.isFinite(performanceTime) ||
		performanceTime <= 0
	) {
		throw new Error(`${label} has no output timestamp yet`);
	}
	return { contextTime, performanceTime };
}

/**
 * The instant in context B heard at the same moment as context time `t` in
 * context A. Both contexts report what they are playing out at a shared
 * performance.now() clock, so mapping through it lines up what is HEARD,
 * output latency included.
 */
export function mapContextTime(from: OutputStamp, to: OutputStamp, t: number): number {
	const heardAtMs = from.performanceTime + (t - from.contextTime) * 1000;
	return to.contextTime + (heardAtMs - to.performanceTime) / 1000;
}

/**
 * The largest step between neighbouring samples when `a` fades out and `b`
 * fades in over `fadeSamples` from sample `start`, with `b` offset by
 * `offsetSamples` (the alignment error). Both are the same track's samples
 * here, so with no error the output is the track itself. The click metric of
 * the quality signal: compared against the track's own steps.
 */
export function maxStepAcrossFade(
	a: Float32Array,
	b: Float32Array,
	start: number,
	fadeSamples: number,
	offsetSamples: number
): number {
	const curves = equalGainCurves(Math.max(2, fadeSamples));
	const out = (i: number): number => {
		const bi = i + offsetSamples;
		const bv = bi >= 0 && bi < b.length ? b[bi] : 0;
		if (i < start) return a[i];
		if (i >= start + fadeSamples) return bv;
		const k = i - start;
		return a[i] * curves.fadeOut[k] + bv * curves.fadeIn[k];
	};
	let max = 0;
	const end = Math.min(a.length - 1, start + fadeSamples + 1);
	for (let i = Math.max(1, start - 1); i <= end; i += 1) {
		max = Math.max(max, Math.abs(out(i) - out(i - 1)));
	}
	return max;
}
