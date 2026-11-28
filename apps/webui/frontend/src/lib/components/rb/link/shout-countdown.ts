/**
 * LINK-104 / LINK-105 (the maintainer, Mon 12 Oct 2026: "It should appear for 3s then disappear. Have
 * 3,2,1 next to the x"): the self-dismissing bubble's countdown, pure timer half. No Svelte,
 * no DOM: `ShoutCountdown.svelte` renders it, `tests/unit/shout-countdown.test.mjs` drives it
 * with mocked timers.
 *
 * Every step is scheduled from the start, never chained, so the close lands at exactly
 * SHOUT_AUTO_DISMISS_MS however late a tick ran.
 */

/** How long a self-dismissing bubble stays up, from the moment it is drawn. */
export const SHOUT_AUTO_DISMISS_MS = 3000;
/** One countdown step: the label reads 3, then 2, then 1. */
export const SHOUT_COUNTDOWN_STEP_MS = 1000;

export interface CountdownTimers {
	setTimeout: (callback: () => void, ms: number) => unknown;
	clearTimeout: (handle: unknown) => void;
}

const REAL_TIMERS: CountdownTimers = {
	setTimeout: (callback, ms) => globalThis.setTimeout(callback, ms),
	clearTimeout: (handle) =>
		globalThis.clearTimeout(handle as ReturnType<typeof globalThis.setTimeout>)
};

/** Whole seconds shown at the start: 3. */
export function countdownStartLabel(): number {
	return Math.round(SHOUT_AUTO_DISMISS_MS / SHOUT_COUNTDOWN_STEP_MS);
}

/**
 * Calls `onTick(3)` now, `onTick(2)` at 1 s, `onTick(1)` at 2 s and `onDone()` at exactly 3 s.
 * Returns the canceler (a bubble that unmounts first never fires `onDone`).
 */
export function startShoutCountdown(
	onTick: (secondsLeft: number) => void,
	onDone: () => void,
	timers: CountdownTimers = REAL_TIMERS
): () => void {
	const start = countdownStartLabel();
	const handles: unknown[] = [];
	onTick(start);
	for (let left = start - 1; left >= 1; left -= 1) {
		const secondsLeft = left;
		handles.push(
			timers.setTimeout(() => onTick(secondsLeft), (start - secondsLeft) * SHOUT_COUNTDOWN_STEP_MS)
		);
	}
	handles.push(timers.setTimeout(onDone, SHOUT_AUTO_DISMISS_MS));
	return () => {
		for (const handle of handles) timers.clearTimeout(handle);
	};
}
