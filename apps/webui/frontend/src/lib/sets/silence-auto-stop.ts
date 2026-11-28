/**
 * Auto-REC silence stop (issue #10375; VirtualDJ and djay automatic recording,
 * behaviour mimicked): stop a recording after `minutes` in which no deck is
 * heard. Pure timer: the page feeds it `deckWasHeard` over every deck and the
 * clock, and calls the stop route when it says `stop`.
 *
 * Requirements (mini-PRD):
 *   ? The silence clock runs from the last heard observation (or the first
 *     observation when none was heard) and restarts on any heard one.
 *     [if] a heard observation does not restart the clock [then ⛔️]
 *   ? `stop` comes once per recording; `reset()` arms it for the next.
 *     [if] observe returns stop twice before reset [then ⛔️]
 *   ? minutes null disables it; 0, negative or non-finite throws naming the value.
 */

export interface SilenceAutoStopOptions {
	/** Minutes of silence before stop; null turns the timer off. */
	minutes: number | null;
}

export interface SilenceAutoStop {
	observe(anyDeckHeard: boolean, nowMs: number): 'stop' | null;
	reset(): void;
}

export function createSilenceAutoStop({ minutes }: SilenceAutoStopOptions): SilenceAutoStop {
	if (
		minutes !== null &&
		(typeof minutes !== 'number' || !Number.isFinite(minutes) || minutes <= 0)
	) {
		throw new RangeError(
			`silence auto-stop minutes must be null or finite and above 0, got ${String(minutes)}`
		);
	}
	const limitMs = minutes === null ? null : minutes * 60_000;
	let silentSinceMs: number | null = null;
	let stopped = false;
	return {
		observe(anyDeckHeard, nowMs) {
			if (!Number.isFinite(nowMs)) {
				throw new RangeError(`silence auto-stop nowMs must be finite, got ${String(nowMs)}`);
			}
			if (limitMs === null || stopped) return null;
			if (anyDeckHeard || silentSinceMs === null) silentSinceMs = nowMs;
			if (anyDeckHeard || nowMs - silentSinceMs < limitMs) return null;
			stopped = true;
			return 'stop';
		},
		reset() {
			silentSinceMs = null;
			stopped = false;
		}
	};
}
