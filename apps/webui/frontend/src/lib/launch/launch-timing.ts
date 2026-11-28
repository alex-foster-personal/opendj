/**
 * OPS-10 / OPS-33 (amended Mon 16 Nov 2026): the launch sequence's timing.
 *
 * Beats 1 to 3 (spin, close, wordmark) always play in full; beat 4 (fill)
 * lasts as long as loading does. Three variants exist so the owner can pick
 * the feel from recordings; `medium` ships until he picks. Pure constants and
 * maths only: no DOM, no timers, so node:test can load it.
 */

export type LaunchVariantId = 'short' | 'medium' | 'slow';

export interface LaunchVariant {
	readonly id: LaunchVariantId;
	/** Beat 1: accelerate, fling the halves out along the divider, decelerate. */
	readonly spinMs: number;
	/** Whole turns, so the spin lands on the resting broken-circle mark. */
	readonly spinTurns: number;
	/** How far each half flies out along the divider at peak speed (SVG units of the 512 mark). */
	readonly flingUnits: number;
	/** Beat 2: the halves slide together until they meet as one closed circle. */
	readonly closeMs: number;
	/** Beat 3: "oDj" fades in on the mark, then "open Dj" below it. */
	readonly wordmarkMs: number;
}

export const LAUNCH_VARIANTS: Readonly<Record<LaunchVariantId, LaunchVariant>> = {
	short: { id: 'short', spinMs: 800, spinTurns: 1, flingUnits: 40, closeMs: 300, wordmarkMs: 500 },
	medium: {
		id: 'medium',
		spinMs: 1200,
		spinTurns: 2,
		flingUnits: 56,
		closeMs: 450,
		wordmarkMs: 750
	},
	slow: { id: 'slow', spinMs: 1700, spinTurns: 3, flingUnits: 72, closeMs: 600, wordmarkMs: 900 }
};

/** The variant that ships until the owner picks one from the recordings. */
export const LAUNCH_VARIANT_DEFAULT: LaunchVariantId = 'medium';

/** Ceiling for beats 1 to 3 together, whatever the variant. */
export const LAUNCH_BEATS_MAX_MS = 3_200;

/** Beat 4 to lift: the glass eases to its lift level, then the overlay fades. */
export const LAUNCH_LIFT_FILL_MS = 150;
export const LAUNCH_LIFT_FADE_MS = 150;

/** Never a trap: lift this long after the engine answered with no library rows. */
export const LAUNCH_NO_ROWS_ESCAPE_MS = 45_000;
/** Never a trap: lift this long after start when the engine never answered. */
export const LAUNCH_NO_ENGINE_ESCAPE_MS = 60_000;

/** Half the chord offset of the shipped broken-circle mark (60 units along
 * the divider): moving each half this far toward the other closes the circle. */
export const LAUNCH_CLOSE_UNITS = 21.21;

/** Beats 1 to 3 in ms; reduced motion shows the closed mark and wordmark at once. */
export function launchBeatsMs(variant: LaunchVariant, reducedMotion: boolean): number {
	if (reducedMotion) return 0;
	return variant.spinMs + variant.closeMs + variant.wordmarkMs;
}

export type LaunchBeat = 'spin' | 'close' | 'wordmark' | 'fill';

/** Which beat is on screen `elapsedMs` after the overlay mounted. */
export function launchBeatAt(
	elapsedMs: number,
	variant: LaunchVariant,
	reducedMotion: boolean
): LaunchBeat {
	if (reducedMotion) return 'fill';
	if (elapsedMs < variant.spinMs) return 'spin';
	if (elapsedMs < variant.spinMs + variant.closeMs) return 'close';
	if (elapsedMs < launchBeatsMs(variant, false)) return 'wordmark';
	return 'fill';
}

/** Resolve a variant id from a URL param value; unknown values fail loud. */
export function parseLaunchVariant(raw: string | null): LaunchVariantId {
	if (raw === null || raw === '') return LAUNCH_VARIANT_DEFAULT;
	if (raw === 'short' || raw === 'medium' || raw === 'slow') return raw;
	throw new Error(`launch_variant must be short, medium or slow, got ${JSON.stringify(raw)}`);
}
