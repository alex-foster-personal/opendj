/**
 * Shared booth position lock math (BOOTH-CONTRACT.md "Position samples", POSITION LOCK). Pure.
 *
 * Used by the control laptop's local headphone cue render (and by both renders in two outputs
 * mode): the local deck plays the same file, and this decides how to keep it on the audio
 * laptop's position. Error = local audible position minus the audio laptop's, at one Link instant.
 *
 *   |error| <= 2 ms          nothing
 *   2 ms < |error| <= 40 ms  a rate trim of at most +/-0.5% (the `boothLock` tempo offset)
 *   |error| > 40 ms          one positioned seek to the audio laptop's position
 *   a jog in the last 150 ms hold (the partner is bending; correcting would fight the hand)
 *   150 ms after a jog       one positioned seek re-locks (the scratch has ended)
 *
 * Requirements:
 *   ✔︎ ✅ 🎯 B2BBOOTH-26 the headphone cue render is position-locked to the audio laptop.
 *     [if] the error is 2.0 ms [then] nothing; at 2.01 ms a trim
 *     [if] the error is 40 ms [then] a trim capped at 0.5%; at 40.01 ms one seek
 *     [if] the last jog was 149 ms ago [then] the lock holds; at 150 ms one seek
 */

export const POSLOCK_DEADBAND_MS = 2;
export const POSLOCK_SEEK_MS = 40;
/** Largest |trim - 1| the lock may hold (0.5%). */
export const POSLOCK_MAX_TRIM = 0.005;
/** The trim aims to remove the error over this long; it is capped by POSLOCK_MAX_TRIM long
 * before, so in practice the trim is the cap for any error over 5 ms. */
export const POSLOCK_TRIM_HORIZON_MS = 1000;
export const POSLOCK_SCRATCH_QUIET_MS = 150;

export type PositionLockAction =
	| { kind: 'none' }
	| { kind: 'hold'; reason: 'jog' }
	| { kind: 'trim'; offset: number }
	| { kind: 'seek'; reason: 'error' | 'scratch_end' };

export interface PositionLockInput {
	/** Local minus remote audible position at one Link instant, ms. */
	errorMs: number;
	/** Ms since the last jog on this deck that has not been re-locked yet; null when none. */
	msSinceJog: number | null;
}

export function decidePositionLock(input: PositionLockInput): PositionLockAction {
	const { errorMs, msSinceJog } = input;
	if (!Number.isFinite(errorMs))
		throw new RangeError(`position lock: error must be finite, got ${errorMs}`);
	if (msSinceJog !== null) {
		if (!Number.isFinite(msSinceJog) || msSinceJog < 0)
			throw new RangeError(
				`position lock: ms since jog must be finite and >= 0, got ${msSinceJog}`
			);
		if (msSinceJog < POSLOCK_SCRATCH_QUIET_MS) return { kind: 'hold', reason: 'jog' };
		return { kind: 'seek', reason: 'scratch_end' };
	}
	const size = Math.abs(errorMs);
	if (size <= POSLOCK_DEADBAND_MS) return { kind: 'none' };
	if (size > POSLOCK_SEEK_MS) return { kind: 'seek', reason: 'error' };
	const pull = Math.min(POSLOCK_MAX_TRIM, size / POSLOCK_TRIM_HORIZON_MS);
	return { kind: 'trim', offset: errorMs > 0 ? 1 - pull : 1 + pull };
}

export function positionLockErrorMs(localMs: number, remoteMs: number): number {
	return localMs - remoteMs;
}
