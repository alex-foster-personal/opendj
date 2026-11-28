/**
 * Grid math the Beat Sync phase lock measures: even grids as stored,
 * flagged (uneven) grids through a smoothed copy of their beat times.
 */
import type { AnlzBeat } from '$lib/rb/anlz-types';
import { classifyGrid, FLAGGED_GRID_CLASSES } from '$lib/rb/grid-quality';

/**
 * Half-width, in beats, of the window an uneven grid's beat times are
 * smoothed over: each beat is replaced by a least-squares line through the
 * 17 beats centered on it (about four bars), read at that beat. The grid is
 * known ahead of the playhead, so the window is CENTERED and the smoothing has
 * no lag: a tempo change is followed as it happens, rounded over the window.
 * 10 ms storage dither is cut to about a millisecond. Measured on the 19
 * uneven grids (private-path-redacted): 4, 8 and 16 give the
 * same re-join count; 16 leaves more of a real tempo step unfollowed.
 */
export const PHASE_LOCK_SMOOTH_HALF_WINDOW_BEATS = 8;

// ------------------------------------------------ what the lock measures

/**
 * `beats` with each time replaced by a least-squares line through the beats
 * within `halfWindowBeats` of it, read at that beat. Near either end the
 * window is whatever part of it exists. Pure; no beat is added or dropped.
 */
export function smoothedBeatTimes(
	beats: readonly AnlzBeat[],
	halfWindowBeats: number = PHASE_LOCK_SMOOTH_HALF_WINDOW_BEATS
): Float64Array {
	if (!Number.isInteger(halfWindowBeats) || halfWindowBeats < 1) {
		throw new RangeError(
			`phase lock: smoothing half window must be >= 1 beat, got ${halfWindowBeats}`
		);
	}
	const stored = new Float64Array(beats.length);
	for (let i = 0; i < stored.length; i++) stored[i] = beats[i].t;
	return _smoothedTimes(stored, halfWindowBeats);
}

/** `smoothedBeatTimes` over plain times (one read of each beat, off any state proxy). */
function _smoothedTimes(stored: Float64Array, halfWindowBeats: number): Float64Array {
	const n = stored.length;
	const out = new Float64Array(n);
	for (let i = 0; i < n; i++) {
		const first = Math.max(0, i - halfWindowBeats);
		const last = Math.min(n - 1, i + halfWindowBeats);
		const count = last - first + 1;
		const origin = stored[i];
		// Least squares of (t - origin) on (index - i); the value at i is the intercept.
		let sumX = 0;
		let sumY = 0;
		let sumXX = 0;
		let sumXY = 0;
		for (let j = first; j <= last; j++) {
			const x = j - i;
			const y = stored[j] - origin;
			sumX += x;
			sumY += y;
			sumXX += x * x;
			sumXY += x * y;
		}
		const spread = count * sumXX - sumX * sumX;
		const slope = spread > 0 ? (count * sumXY - sumX * sumY) / spread : 0;
		out[i] = origin + (sumY - slope * sumX) / count;
	}
	return out;
}

/** A grid as the lock reads it: stored times when even, smoothed when not. */
interface LockGrid {
	times: Float64Array;
	smoothed: boolean;
	/** The source grid this was built from, to notice an in-place edit. */
	firstSec: number;
	lastSec: number;
}

const _lockGrids = new WeakMap<readonly AnlzBeat[], LockGrid>();

export function _lockGrid(beats: readonly AnlzBeat[]): LockGrid | null {
	const n = beats.length;
	if (n < 2) return null;
	const cached = _lockGrids.get(beats);
	if (
		cached !== undefined &&
		cached.times.length === n &&
		cached.firstSec === beats[0].t &&
		cached.lastSec === beats[n - 1].t
	) {
		return cached;
	}
	const stored = new Float64Array(n);
	for (let i = 0; i < n; i++) stored[i] = beats[i].t;
	// The ONE rule the deck badge and the library flag read (GRIDFLAG-01).
	const smoothed = FLAGGED_GRID_CLASSES.includes(classifyGrid(Array.from(stored)).gridClass);
	const times = smoothed ? _smoothedTimes(stored, PHASE_LOCK_SMOOTH_HALF_WINDOW_BEATS) : stored;
	const grid: LockGrid = { times, smoothed, firstSec: beats[0].t, lastSec: beats[n - 1].t };
	_lockGrids.set(beats, grid);
	return grid;
}

/** `gridBeatPosition` over a lock grid's times. */
export function _lockBeatPosition(times: Float64Array, positionSec: number): number | null {
	const n = times.length;
	if (!Number.isFinite(positionSec)) return null;
	if (positionSec < times[0] || positionSec >= times[n - 1]) return null;
	let lo = 0;
	let hi = n - 1;
	while (hi - lo > 1) {
		const mid = (lo + hi) >> 1;
		if (times[mid] <= positionSec) lo = mid;
		else hi = mid;
	}
	const span = times[lo + 1] - times[lo];
	if (!(span > 0)) return null;
	return lo + (positionSec - times[lo]) / span;
}

/**
 * Fractional beat index of `positionSec` on the grid the lock measures:
 * `gridBeatPosition` for an even grid, the smoothed grid for a flagged one.
 * A phase view reads this so it shows 0 where the lock reads 0 (Sol P1 4350124721).
 */
export function lockBeatPosition(beats: readonly AnlzBeat[], positionSec: number): number | null {
	const grid = _lockGrid(beats);
	return grid === null ? null : _lockBeatPosition(grid.times, positionSec);
}

/**
 * Seconds per beat around `beatPos`. A smoothed grid's own interval is already
 * a window average. An even grid's single interval carries up to a millisecond
 * of storage rounding (0.2% at 128 BPM), so it is averaged over the same window.
 */
export function _localPeriodSec(grid: LockGrid, beatPos: number): number {
	const last = grid.times.length - 1;
	const i = Math.min(Math.floor(beatPos), last - 1);
	if (grid.smoothed) return grid.times[i + 1] - grid.times[i];
	const from = Math.max(0, i - PHASE_LOCK_SMOOTH_HALF_WINDOW_BEATS);
	const to = Math.min(last, i + 1 + PHASE_LOCK_SMOOTH_HALF_WINDOW_BEATS);
	return (grid.times[to] - grid.times[from]) / (to - from);
}
