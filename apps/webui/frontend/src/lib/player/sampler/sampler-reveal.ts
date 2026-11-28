/**
 * Edge sampler reveal key (issue #14912, spec `private-path-redacted` 7.1, 7.3).
 *
 * In `hold_option` mode (the default) an edge wakes only while Left Option is
 * held; in `hover` mode the pointer alone wakes it, as before. A loop drag that
 * began inside the app wakes an edge in both modes (spec 3.1 item 3). Left
 * Option is shared with the technically-working reveal: in tech mode both
 * reveal together, out of it only the sampler does. Right Option stays the
 * large library and is never the reveal key. Pure: no DOM, no store.
 */

export type SamplerReveal = 'hover' | 'hold_option';

/** The physical key that reveals the sampler in `hold_option` mode (matched on `code`, not `key`). */
const SAMPLER_REVEAL_CODE = 'AltLeft';

/** True when `value` is a reveal mode the pref and the bus command accept. */
export function isSamplerReveal(value: unknown): value is SamplerReveal {
	return value === 'hover' || value === 'hold_option';
}

/** True when the edges may wake from the pointer now: always in hover mode, else while the key is held. */
export function revealOpen(mode: SamplerReveal, keyHeld: boolean): boolean {
	return mode === 'hover' || keyHeld;
}

export interface RevealKeyEvent {
	code: string;
	altKey: boolean;
}

/**
 * Next held state of the reveal key after a key event. Left Option down holds it and
 * Left Option up releases it; any other key seen with Option up also releases it,
 * so a keyup lost to another window cannot leave the edges awake.
 */
export function nextRevealHeld(
	held: boolean,
	type: 'keydown' | 'keyup',
	ev: RevealKeyEvent
): boolean {
	if (ev.code === SAMPLER_REVEAL_CODE) return type === 'keydown';
	return held && ev.altKey;
}
