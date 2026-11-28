function assertDuration(durationSec: number): void {
	if (!Number.isFinite(durationSec) || durationSec <= 0) {
		throw new RangeError('durationSec must be positive and finite');
	}
}

/** Constant-acceleration playback rate, clamped before and after the ramp. */
export function spinUpRate(tSec: number, durationSec: number): number {
	assertDuration(durationSec);
	return Math.min(1, Math.max(0, tSec / durationSec));
}

/** Source seconds covered: the integral of the rate over the ramp is durationSec / 2. */
export function spinUpDistanceSec(durationSec: number): number {
	assertDuration(durationSec);
	return durationSec / 2;
}

/** Source seconds behind plain playback at ramp completion. */
export function spinUpLagSec(durationSec: number): number {
	assertDuration(durationSec);
	return durationSec / 2;
}
