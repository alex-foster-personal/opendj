/**
 * Hosted replay A/V drift (private-path-redacted sections 9 and 11).
 *
 * Each sample pairs a control event's dispatch time with its `audio.currentTime`
 * target, both in ms. The run passes when p95 lateness is under 20 ms, no event is
 * over 100 ms late, and later windows do not drift away from the first one.
 */

export const DRIFT_P95_MAX_MS = 20;
export const DRIFT_LATE_VETO_MS = 100;
/** One window per minute when sampled every second. */
export const DRIFT_WINDOW_SAMPLES = 60;
/** A later window's mean lateness this far above the first window counts as growth. */
export const DRIFT_GROWTH_MS = 10;

export interface DriftSample {
	dispatchMs: number;
	targetMs: number;
}

export interface ReplayDriftReport {
	p95Ms: number;
	/** Index of the first sample more than 100 ms late, or null. */
	lateIndex: number | null;
	driftGrowth: boolean;
	passed: boolean;
}

function percentile95(values: number[]): number {
	if (values.length === 0) return 0;
	const sorted = [...values].sort((a, b) => a - b);
	return sorted[Math.min(sorted.length - 1, Math.ceil(sorted.length * 0.95) - 1)];
}

function mean(values: number[]): number {
	return values.reduce((sum, v) => sum + v, 0) / values.length;
}

export function scoreReplayDrift(
	samples: readonly DriftSample[],
	windowSamples: number = DRIFT_WINDOW_SAMPLES
): ReplayDriftReport {
	const lateness = samples.map((s) => s.dispatchMs - s.targetMs);
	const p95Ms = percentile95(lateness.map((v) => Math.abs(v)));
	const late = lateness.findIndex((v) => v > DRIFT_LATE_VETO_MS);
	const windows: number[] = [];
	for (let start = 0; start + windowSamples <= lateness.length; start += windowSamples) {
		windows.push(mean(lateness.slice(start, start + windowSamples)));
	}
	const driftGrowth = windows.slice(1).some((w) => w - windows[0] > DRIFT_GROWTH_MS);
	const lateIndex = late === -1 ? null : late;
	return {
		p95Ms,
		lateIndex,
		driftGrowth,
		passed: p95Ms < DRIFT_P95_MAX_MS && lateIndex === null && !driftGrowth
	};
}
