/**
 * Bar math shared by the plan executor and the waveform overlay. It lives apart from agent-plan.ts so WaveRow's path
 * reaches it without pulling the executor into /performance's first load.
 *
 * Bars are counted on a deck's DOWNBEATS (`n === 1`), as apps/autodj/profile.py numbers them.
 */

export function downbeatsMs(beatgrid: readonly { n: number; time_ms: number }[]): number[] {
	return beatgrid.filter((beat) => beat.n === 1).map((beat) => beat.time_ms);
}

/** 1-based fractional bar at `positionMs` (apps/autodj/profile.py `bar_at`). */
export function barAt(downbeats: readonly number[], positionMs: number): number {
	if (downbeats.length < 2) throw new Error('no_grid');
	const last = downbeats.length - 1;
	if (positionMs < downbeats[0])
		return 1 + (positionMs - downbeats[0]) / (downbeats[1] - downbeats[0]);
	if (positionMs >= downbeats[last])
		return 1 + last + (positionMs - downbeats[last]) / (downbeats[last] - downbeats[last - 1]);
	let lo = 0;
	let hi = last;
	while (hi - lo > 1) {
		const mid = (lo + hi) >> 1;
		if (downbeats[mid] <= positionMs) lo = mid;
		else hi = mid;
	}
	return 1 + lo + (positionMs - downbeats[lo]) / (downbeats[lo + 1] - downbeats[lo]);
}

/** The playhead (ms) at 1-based fractional bar `bar`: the inverse of `barAt`. */
export function msAtBar(downbeats: readonly number[], bar: number): number {
	if (downbeats.length < 2) throw new Error('no_grid');
	const last = downbeats.length - 1;
	const index = Math.floor(bar - 1);
	if (index < 0) return downbeats[0] + (bar - 1) * (downbeats[1] - downbeats[0]);
	if (index >= last)
		return downbeats[last] + (bar - 1 - last) * (downbeats[last] - downbeats[last - 1]);
	return downbeats[index] + (bar - 1 - index) * (downbeats[index + 1] - downbeats[index]);
}

/** Downbeat timestamps in ms from ANLZ beats (`t` is seconds). */
export function downbeatsMsFromBeatTimes(beats: readonly { n: number; t: number }[]): number[] {
	return beats.filter((beat) => beat.n === 1).map((beat) => beat.t * 1000);
}

/** Fractional bars from `positionMs` to the last downbeat on the grid. */
export function remainingFractionalBars(downbeats: readonly number[], positionMs: number): number {
	if (downbeats.length === 0) return 0;
	const at = barAt(downbeats, positionMs);
	return Math.max(0, downbeats.length + 1 - at);
}

/** Wall-clock span of `bars` downbeats from `startBar` (1-based), corrected by deck pitch. */
export function barSpanSec(
	downbeats: readonly number[],
	startBar: number,
	bars: number,
	pitch: number
): number {
	if (downbeats.length < 2 || bars <= 0) return 0;
	const safePitch = pitch > 0 ? pitch : 1;
	const startMs = msAtBar(downbeats, startBar);
	const endMs = msAtBar(downbeats, startBar + bars);
	return ((endMs - startMs) / 1000) * safePitch;
}

/** AudioContext time `barOffset` bars after `anchor`, on the anchor deck timeline. */
export function contextSecAtBarOffset(
	anchor: { context_sec: number; position_ms: number; pitch: number },
	downbeats: readonly number[],
	barOffset: number
): number {
	const pitch = anchor.pitch > 0 ? anchor.pitch : 1;
	const atBar = barAt(downbeats, anchor.position_ms);
	const targetMs = msAtBar(downbeats, atBar + barOffset);
	return anchor.context_sec + (targetMs - anchor.position_ms) / pitch / 1000;
}
