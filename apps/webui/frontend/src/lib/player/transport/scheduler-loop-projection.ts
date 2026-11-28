/**
 * Loop projection and natural end for the scheduler machine (#11130 part 2).
 *
 * Pure: no DOM, no AudioContext, no engine imports. The machine holds one
 * clock segment per deck (`_ClockSegment`); this module answers three things
 * it needs from that segment without touching `audio-engine.svelte.ts`:
 *
 * - where the playhead is at a context time, and how many times an engaged
 *   loop has wrapped to get there (`projectSegment`);
 * - the master position a BAR sync locks to, projected loop-aware from the
 *   master's segment, and the follower plan for it (`planBarSyncProjection`);
 * - the natural-end effect, emitted once per arrival at the track end and
 *   re-armed only by leaving it (`stepNaturalEnd`).
 *
 * Wiring into the engine is part 3; loop semantics stay in `loops.ts`.
 */

import {
	computeFollowerSyncPlan,
	gridBeatPosition,
	type FollowerSyncPlan
} from '$lib/rb/beat-sync-math';
import type { AnlzBeat } from '$lib/rb/anlz-types';
import { _positionForSegment, deckReachedEnd, type _ClockSegment } from './schedule-math';

export interface SegmentProjection {
	positionSec: number;
	/** Whole loop wraps between the segment start and the projected instant. */
	wraps: number;
}

/** Project `segment` to context time `at`: the loop-aware position plus the
 * number of engaged-loop wraps taken to reach it. */
export function projectSegment(
	segment: _ClockSegment,
	at: number,
	durationSec: number
): SegmentProjection {
	const positionSec = _positionForSegment(segment, at, durationSec);
	const loop = segment.loop;
	if (!segment.active || loop === null || !loop.engaged) return { positionSec, wraps: 0 };
	const loopStart = loop.in_ms / 1000;
	const span = loop.out_ms / 1000 - loopStart;
	const linear =
		segment.startPositionSec + Math.max(0, at - segment.startContextTime) * segment.tempoRatio;
	const wraps = linear >= loopStart + span ? Math.floor((linear - loopStart) / span) : 0;
	return { positionSec, wraps };
}

/** Bar phase in beats, within [0, 4): beat-in-bar (n - 1) plus the fraction
 * through that beat. Null off the grid. */
export function barPhaseAt(beats: readonly AnlzBeat[], positionSec: number): number | null {
	const index = gridBeatPosition(beats, positionSec);
	if (index === null) return null;
	const whole = Math.floor(index);
	return beats[whole].n - 1 + (index - whole);
}

export interface BarSyncProjectionInput {
	master: _ClockSegment;
	masterGrid: readonly AnlzBeat[];
	masterDurationSec: number;
	followerGrid: readonly AnlzBeat[];
	followerPositionSec: number;
	currentContextTimeSec: number;
	syncAtContextTimeSec: number;
	minFollowerTempoRatio: number;
	maxFollowerTempoRatio: number;
}

/** BAR sync from the master's clock segment: project the master loop-aware to
 * the sync instant, then plan the follower on the same beat number and phase,
 * so downbeats land together, not only beats. */
export function planBarSyncProjection(input: BarSyncProjectionInput): FollowerSyncPlan {
	const { positionSec } = projectSegment(
		input.master,
		input.syncAtContextTimeSec,
		input.masterDurationSec
	);
	return computeFollowerSyncPlan({
		masterGrid: input.masterGrid,
		followerGrid: input.followerGrid,
		masterPositionAtSyncSec: positionSec,
		masterTempoRatio: input.master.tempoRatio,
		followerPositionSec: input.followerPositionSec,
		currentContextTimeSec: input.currentContextTimeSec,
		syncAtContextTimeSec: input.syncAtContextTimeSec,
		minFollowerTempoRatio: input.minFollowerTempoRatio,
		maxFollowerTempoRatio: input.maxFollowerTempoRatio,
		mode: 'bar'
	});
}

export interface NaturalEndState {
	/** The end effect has fired for the current arrival at the track end. */
	ended: boolean;
}

export const NATURAL_END_IDLE: NaturalEndState = { ended: false };

/** One observation of the playhead. Emits `natural-end` once on arrival at
 * the track end (no engaged loop); staying there emits nothing more, and
 * leaving it (a seek back) re-arms without emitting. */
export function stepNaturalEnd(
	state: NaturalEndState,
	positionSec: number,
	durationSec: number,
	loop: _ClockSegment['loop']
): { state: NaturalEndState; effect: 'natural-end' | null } {
	const atEnd = deckReachedEnd(positionSec, durationSec, loop);
	if (!atEnd) return { state: NATURAL_END_IDLE, effect: null };
	if (state.ended) return { state, effect: null };
	return { state: { ended: true }, effect: 'natural-end' };
}
