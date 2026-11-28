/**
 * Beat FX SHIMMER amount and sparkle definitions (issue #15524, parent #10228).
 *
 * Amount steps are the DJM-V10-LF ones (manual p. 62 and p. 75). Pure: no DSP,
 * so the processor and kernel PRs build on fixed numbers.
 *
 * The amount law is provisional: endpoints and the step-50 pivot are fixed by
 * the issue, the curve between them is calibrated by the blind A/B render (#10299).
 */
import { REVERB_FDN_PARAMS } from './reverb-fdn';

//--------------------------------------------------------------------- constants

export const SHIMMER_AMOUNT_STEPS = [1, 10, 25, 50, 75, 90, 100] as const;
export type ShimmerAmountStep = (typeof SHIMMER_AMOUNT_STEPS)[number];
/** Loop gain ceiling: the pitch-shifted feedback never reaches unity. */
export const SHIMMER_LOOP_GAIN_MAX = 0.95;
/** Amount step whose RT60 is the FDN default tail. */
export const SHIMMER_RT60_PIVOT_STEP = 50;

//--------------------------------------------------------------------- laws

/** Nearest DJM amount step; a tie goes to the lower step. */
export function snapShimmerAmount(value: number): ShimmerAmountStep {
	if (!Number.isFinite(value)) throw new RangeError(`SHIMMER amount must be finite, got ${value}`);
	let best: ShimmerAmountStep = SHIMMER_AMOUNT_STEPS[0];
	for (const step of SHIMMER_AMOUNT_STEPS) {
		if (Math.abs(step - value) < Math.abs(best - value)) best = step;
	}
	return best;
}

/**
 * RT60 in seconds for an amount step: geometric from rt60.min at step 1 to the
 * FDN default at step 50, then geometric to rt60.max at step 100.
 */
export function shimmerRt60(step: ShimmerAmountStep): number {
	if (!(SHIMMER_AMOUNT_STEPS as readonly number[]).includes(step)) {
		throw new RangeError(
			`SHIMMER amount step must be one of ${SHIMMER_AMOUNT_STEPS.join(', ')}, got ${step}`
		);
	}
	const { min, max, default: pivot } = REVERB_FDN_PARAMS.rt60;
	const first = SHIMMER_AMOUNT_STEPS[0];
	const last = SHIMMER_AMOUNT_STEPS[SHIMMER_AMOUNT_STEPS.length - 1];
	if (step === SHIMMER_RT60_PIVOT_STEP) return pivot;
	if (step < SHIMMER_RT60_PIVOT_STEP) {
		return min * (pivot / min) ** ((step - first) / (SHIMMER_RT60_PIVOT_STEP - first));
	}
	return (
		pivot * (max / pivot) ** ((step - SHIMMER_RT60_PIVOT_STEP) / (last - SHIMMER_RT60_PIVOT_STEP))
	);
}

/** Sparkle rate 0..1 to pitch-shifted feedback gain, clamped to 0..SHIMMER_LOOP_GAIN_MAX. */
export function sparkleFeedbackGain(rate: number): number {
	if (!Number.isFinite(rate))
		throw new RangeError(`SHIMMER sparkle rate must be finite, got ${rate}`);
	return Math.min(Math.max(rate, 0), 1) * SHIMMER_LOOP_GAIN_MAX;
}
