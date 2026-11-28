/** Pure linear-amplitude gain math for Beat FX variants (issue #15775). */

/** Dry amplitude at a normalized level (0..1); wet amplitude is the level itself. */
export function dryGainFor(law: 'balance' | 'dry_held', level: number): number {
	if (law !== 'balance' && law !== 'dry_held') {
		throw new TypeError(`Unsupported law: ${law}`);
	}
	if (!Number.isFinite(level) || level < 0 || level > 1) {
		throw new RangeError('level must be finite and within [0, 1]');
	}
	return law === 'dry_held' ? 1 : 1 - level;
}

/** Invert balance's wet/dry amplitude ratio for an explicit depth in dB. */
export function initialKnobForDepth(depthDb: -9 | -6 | -3): number {
	if (depthDb !== -9 && depthDb !== -6 && depthDb !== -3) {
		throw new RangeError('depthDb must be -9, -6 or -3');
	}
	const ratio = 10 ** (depthDb / 20);
	return ratio / (1 + ratio);
}

/** Wet return multiplier after OFF, in milliseconds; negative time is pre-OFF unity. */
export function wetReturnAfterOff(trails: 'ring' | 'stop', msSinceOff: number): number {
	if (trails !== 'ring' && trails !== 'stop') {
		throw new TypeError(`Unsupported trails: ${trails}`);
	}
	if (!Number.isFinite(msSinceOff)) {
		throw new RangeError('msSinceOff must be finite');
	}
	if (trails === 'ring' || msSinceOff <= 0) return 1;
	if (msSinceOff >= 12) return 0;
	return 1 - msSinceOff / 12;
}
