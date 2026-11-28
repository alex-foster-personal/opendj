/**
 * DIALQ: when a queued dial or fader move starts, counted in beats on the master grid
 * (private-path-redacted).
 *
 * the maintainer, Fri 20 Nov 2026: "queue them with cmd opt shift pushing the animation to eg
 * beginning of next bar vs phase ... Timings ofc always default to beats as our core
 * central index, instead of time."
 *
 * Keys, with a dial or fader selected (Cmd+digit stays the #9453 jump):
 *   digit            now
 *   Cmd+Opt+digit    next beat
 *   Opt+digit        next bar (next downbeat)
 *   Shift+digit      next phrase (4 bars, the B2B phrase lines' LINK_PHRASE_BARS, from the grid's first downbeat)
 * With no grid on the master (or no master playing) the same keys count seconds
 * (1, 4, 16 s) and every label says seconds.
 *
 * Requirements (mini-PRD):
 *   ✔︎ The start of a queued move is the first beat, downbeat or 4-bar boundary strictly after now.
 *     [if] now sits exactly on a downbeat and Opt is held [then] the start is not the NEXT downbeat [then ⛔️]
 *     [if] the phrase start is not a multiple of 4 downbeats from the grid's first downbeat [then ⛔️]
 *   ✔︎ The countdown is the whole beats left, 1 on the last beat before the start.
 *     [if] 3.5 beats remain and the countdown is not 4 [then ⛔️]
 *   ✔︎ No grid falls back to seconds and says so.
 *     [if] an empty grid yields a beat start instead of a seconds start [then ⛔️]
 *
 * Pure: no Svelte, no DOM, no engine import. The keys themselves live in commanded-keys.ts.
 */
import type { DialQueueAt } from './commanded-keys';

export type { DialQueueAt };

export type DialQueueUnit = 'beats' | 'seconds';

/** Bars per phrase for Shift+digit: the B2B phrase lines' 4 (LINK_PHRASE_BARS, GRID's master clock). */
export const DIAL_QUEUE_PHRASE_BARS = 4;
/** Seconds a queue key waits when the master has no beatgrid. */
export const DIAL_QUEUE_FALLBACK_S: Readonly<Record<Exclude<DialQueueAt, 'now'>, number>> = {
	beat: 1,
	bar: 4,
	phrase: 16
};

export interface GridBeat {
	/** 1 on a downbeat. */
	n: number;
	time_ms: number;
}

export type DialQueueStart =
	{ unit: 'beats'; start_ms: number } | { unit: 'seconds'; delay_ms: number };

function _firstAfter(rows: readonly GridBeat[], positionMs: number): GridBeat | null {
	for (const row of rows) if (row.time_ms > positionMs) return row;
	return null;
}

/**
 * Where a move queued at `at` starts on the clock deck's track (beats), or how long it waits
 * (seconds, when `grid` is null or empty). `now` starts at the playhead.
 */
export function resolveDialQueueStart(
	at: DialQueueAt,
	positionMs: number,
	grid: readonly GridBeat[] | null
): DialQueueStart {
	if (!Number.isFinite(positionMs)) throw new RangeError('clock position_ms must be finite');
	if (grid === null || grid.length === 0) {
		return { unit: 'seconds', delay_ms: at === 'now' ? 0 : DIAL_QUEUE_FALLBACK_S[at] * 1000 };
	}
	if (at === 'now') return { unit: 'beats', start_ms: positionMs };
	const downbeats = grid.filter((beat) => beat.n === 1);
	let row: GridBeat | null;
	if (at === 'beat') {
		row = _firstAfter(grid, positionMs);
	} else if (at === 'bar') {
		row = _firstAfter(downbeats, positionMs);
	} else {
		row = _firstAfter(
			downbeats.filter((_, index) => index % DIAL_QUEUE_PHRASE_BARS === 0),
			positionMs
		);
	}
	if (row === null) throw new Error('no_grid');
	return { unit: 'beats', start_ms: row.time_ms };
}

/** Whole beats left before `startMs`: the grid beats in (position, start]; 0 once it has started. */
export function beatsUntil(grid: readonly GridBeat[], positionMs: number, startMs: number): number {
	let count = 0;
	for (const row of grid) {
		if (row.time_ms > startMs) break;
		if (row.time_ms > positionMs) count += 1;
	}
	return count;
}

/** Track ms from `positionMs` to the next grid beat, or null past the grid's end. */
export function msToNextBeat(grid: readonly GridBeat[], positionMs: number): number | null {
	const next = _firstAfter(grid, positionMs);
	return next === null ? null : next.time_ms - positionMs;
}

/** The track ms of one beat around `positionMs` (the gap between the beats either side). */
export function beatLengthMs(grid: readonly GridBeat[], positionMs: number): number | null {
	for (let i = 1; i < grid.length; i += 1) {
		if (grid[i].time_ms > positionMs) return grid[i].time_ms - grid[i - 1].time_ms;
	}
	return null;
}

/** Whole seconds left on a seconds countdown, 1 in the last second. */
/** DIALQ agent parity: the start `beats` grid beats after now (beats), or `beats` seconds away with no grid. */
export function resolveDialQueueStartInBeats(
	beats: number,
	positionMs: number,
	grid: readonly GridBeat[] | null
): DialQueueStart {
	if (!Number.isInteger(beats) || beats < 1)
		throw new RangeError(`in_beats must be a whole number >= 1, got ${beats}`);
	if (grid === null || grid.length === 0) return { unit: 'seconds', delay_ms: beats * 1000 };
	let seen = 0;
	for (const row of grid) {
		if (row.time_ms <= positionMs) continue;
		seen += 1;
		if (seen === beats) return { unit: 'beats', start_ms: row.time_ms };
	}
	throw new Error('no_grid');
}

export function secondsUntil(nowMs: number, startWallMs: number): number {
	return Math.max(0, Math.ceil((startWallMs - nowMs) / 1000));
}

/** Track ms on `deck` for a track ms on the clock deck: equal on the clock deck, else scaled by both decks' speeds. */
export function clockMsOnDeck(
	clockMs: number,
	clock: { position_ms: number; speed: number },
	deck: { position_ms: number; speed: number }
): number {
	if (!(clock.speed > 0) || !(deck.speed > 0)) throw new RangeError('deck speeds must be > 0');
	return deck.position_ms + ((clockMs - clock.position_ms) / clock.speed) * deck.speed;
}

/** The short label next to a ghost, e.g. `4` (beats) or `3s` (seconds). */
export function countdownLabel(left: number, unit: DialQueueUnit): string {
	return unit === 'beats' ? String(left) : `${left}s`;
}
