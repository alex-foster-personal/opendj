/**
 * Scratch playback rate from the hand on an on-screen platter (#10097).
 *
 * The rate follows the hand's angular velocity against a 33 1/3 rpm platter:
 * one revolution per REV_SECONDS plays at rate 1, normal speed. Direct is the
 * raw rate. Smoothed runs it through a one-pole low-pass on each frame's real
 * dt, so pointer jitter and uneven frame times do not reach the voice as
 * zipper noise. Pure, so the voice and JogDial only plumb numbers.
 */

/** One platter revolution at 33 1/3 rpm. */
export const REV_SECONDS = 1.8;
/** Smoothed mode's one-pole time constant. */
export const SMOOTH_TAU_MS = 30;

export type ScratchMode = 'direct' | 'smoothed';

export interface ScratchSample {
	tMs: number;
	angleRad: number;
}

/** Wraps into (-pi, pi]: pointer angles come from atan2 and jump by 2pi at the seam. */
const _wrapAngle = (a: number): number =>
	a - 2 * Math.PI * Math.ceil((a - Math.PI) / (2 * Math.PI));

/**
 * One rate per accepted frame; the first sample is only the reference. A frame
 * with dt <= 0 is dropped and leaves the reference alone. The wrap assumes the
 * hand moves less than half a revolution per frame (about 0.9 s at rate 1).
 */
export function scratchRates(samples: readonly ScratchSample[], mode: ScratchMode): number[] {
	const rates: number[] = [];
	if (samples.length === 0) return rates;
	let prev = samples[0];
	let smoothed: number | null = null;
	for (const sample of samples.slice(1)) {
		const dt = sample.tMs - prev.tMs;
		if (dt <= 0) continue;
		const raw =
			_wrapAngle(sample.angleRad - prev.angleRad) / (2 * Math.PI) / (dt / (REV_SECONDS * 1000));
		prev = sample;
		if (mode === 'direct') {
			rates.push(raw);
		} else if (mode === 'smoothed') {
			// Seeded with the first raw rate: a zero seed leaves a steady hand
			// short of rate 1 (about 0.964 after 100 ms).
			smoothed =
				smoothed === null ? raw : smoothed + (1 - Math.exp(-dt / SMOOTH_TAU_MS)) * (raw - smoothed);
			rates.push(smoothed);
		} else {
			const _exhaustive: never = mode;
			throw new Error(`Unhandled scratch mode: ${String(_exhaustive)}`);
		}
	}
	return rates;
}
