/**
 * AutoPlay volume handoff: channel faders plus the crossfader over 4-8 outgoing bars.
 *
 * Pure schedule construction lives here; the controller dispatches through performance-ipc.
 * Issue #11181, parent #336.
 */
import type { DeckId } from '$lib/rb/deck-slots';
import { handoverGains } from '$lib/rb/deck-move';
import type { AutoPlayMixPair } from '$lib/rb/auto-play-windows';
import type { CrossfaderAssign } from '$lib/rb/mixer-types';
import {
	barAt,
	barSpanSec,
	contextSecAtBarOffset,
	downbeatsMsFromBeatTimes,
	remainingFractionalBars
} from '$lib/rb/plan-bars';
import { STEP_LOOKAHEAD_S } from '$lib/rb/agent-plan';
import { MAX_SCHEDULE_AHEAD_S } from '$lib/rb/scheduled-mixer-write';
import type { PerformanceCommand } from '$lib/rb/performance-ipc-types';

export const AUTO_PLAY_CROSSFADE_MIN_BARS = 4;
export const AUTO_PLAY_CROSSFADE_MAX_BARS = 8;

export type AutoPlayCrossfadeCommand = Extract<
	PerformanceCommand,
	{ type: 'fader' } | { type: 'crossfader' }
> & { at_context_sec: number; step_id: string };

export interface AutoPlayCrossfadeBuildInput {
	handoff_id: string;
	source_deck: DeckId;
	follower_deck: DeckId;
	mix_pair: AutoPlayMixPair | null;
	outgoing_beats: readonly { n: number; t: number; bpm?: number }[];
	anchor: { context_sec: number; position_ms: number; pitch: number } | null;
	source_fader: number;
	follower_target_fader: number;
	crossfader: number;
	source_assign: CrossfaderAssign;
	follower_assign: CrossfaderAssign;
}

/** Bars the overlap spans: mix windows when present, else 4-8 from the outgoing grid. */
export function resolveAutoPlayCrossfadeBars(
	mixPair: AutoPlayMixPair | null,
	outgoingBeats: readonly { n: number; t: number }[],
	positionMs: number
): number {
	const downbeats = downbeatsMsFromBeatTimes(outgoingBeats);
	const clamp = (bars: number) =>
		Math.min(AUTO_PLAY_CROSSFADE_MAX_BARS, Math.max(AUTO_PLAY_CROSSFADE_MIN_BARS, bars));
	const out = mixPair?.out ?? null;
	if (out !== null) {
		const fromWindows = Math.min(out.max_bars, mixPair?.in?.max_bars ?? out.max_bars);
		return clamp(fromWindows);
	}
	const remaining = remainingFractionalBars(downbeats, positionMs);
	return clamp(Math.min(remaining, AUTO_PLAY_CROSSFADE_MAX_BARS));
}

function _crossfaderTargets(
	start: number,
	sourceAssign: CrossfaderAssign,
	followerAssign: CrossfaderAssign
): { start: number; end: number } {
	if (sourceAssign === 'THRU' || followerAssign === 'THRU') {
		return { start, end: start };
	}
	const favorB = followerAssign === 'B' && sourceAssign === 'A';
	const favorA = followerAssign === 'A' && sourceAssign === 'B';
	if (favorB) return { start, end: 1 };
	if (favorA) return { start, end: 0 };
	return { start, end: 0.5 };
}

function _lerp(a: number, b: number, t: number): number {
	return a + (b - a) * t;
}

/**
 * Equal-power fader plus crossfader steps from handover start through `fadeBars`.
 * Each fader step is stamped with `at_context_sec` for `scheduleStep`.
 */
export function buildAutoPlayCrossfadeSchedule(
	input: AutoPlayCrossfadeBuildInput
): AutoPlayCrossfadeCommand[] {
	const downbeats = downbeatsMsFromBeatTimes(input.outgoing_beats);
	if (downbeats.length < 2 || input.anchor === null) return [];
	const fadeBars = resolveAutoPlayCrossfadeBars(
		input.mix_pair,
		input.outgoing_beats,
		input.anchor.position_ms
	);
	const { start: xfStart, end: xfEnd } = _crossfaderTargets(
		input.crossfader,
		input.source_assign,
		input.follower_assign
	);
	const times = Array.from({ length: fadeBars + 1 }, (_, i) =>
		contextSecAtBarOffset(input.anchor!, downbeats, i)
	);
	return _fadeSteps(input, times, xfStart, xfEnd);
}

/** Equal-power fader plus crossfader steps, one point per time in `times` (handover start to end). */
function _fadeSteps(
	input: AutoPlayFadeLevels,
	times: readonly number[],
	xfStart: number,
	xfEnd: number
): AutoPlayCrossfadeCommand[] {
	const steps: AutoPlayCrossfadeCommand[] = [];
	const last = times.length - 1;
	times.forEach((at, i) => {
		const progress = i / last;
		const gains = handoverGains(progress);
		const suffix = `${i}`;
		steps.push({
			type: 'fader',
			deck: input.source_deck,
			value: input.source_fader * gains.source,
			at_context_sec: at,
			step_id: `${input.handoff_id}:out-fader:${suffix}`
		});
		steps.push({
			type: 'fader',
			deck: input.follower_deck,
			value: input.follower_target_fader * gains.target,
			at_context_sec: at,
			step_id: `${input.handoff_id}:in-fader:${suffix}`
		});
		steps.push({
			type: 'crossfader',
			value: _lerp(xfStart, xfEnd, progress),
			at_context_sec: at,
			step_id: `${input.handoff_id}:xfader:${suffix}`
		});
	});
	return steps;
}

/** Shortest timed fade: the follower must be audible almost at once even with one second left. */
export const AUTO_PLAY_TIMED_FADE_MIN_S = 1;
/** Tempo assumed for the timed fade's length when the outgoing track reports none. */
const TIMED_FADE_ASSUMED_BPM = 120;

export type AutoPlayFadeLevels = Pick<
	AutoPlayCrossfadeBuildInput,
	| 'handoff_id'
	| 'source_deck'
	| 'follower_deck'
	| 'source_fader'
	| 'follower_target_fader'
	| 'crossfader'
	| 'source_assign'
	| 'follower_assign'
>;

export interface AutoPlayTimedFadeInput extends AutoPlayFadeLevels {
	now_context_sec: number;
	remaining_ms: number | null;
	bpm: number | null;
}

/** The beat path's longest span in seconds at the track's tempo, cut to what is left of the outgoing track. */
export function autoPlayTimedFadeSec(remainingMs: number | null, bpm: number | null): number {
	const tempo = bpm !== null && bpm > 0 ? bpm : TIMED_FADE_ASSUMED_BPM;
	const nominal = (AUTO_PLAY_CROSSFADE_MAX_BARS * 4 * 60) / tempo;
	const left = remainingMs === null ? nominal : remainingMs / 1000;
	return Math.max(AUTO_PLAY_TIMED_FADE_MIN_S, Math.min(nominal, left));
}

/**
 * The same fade on the audio clock when the outgoing deck has no beat grid or no anchor: the follower always ends
 * at its fader with the crossfader on its side, so it is audible, never left at the primed zero.
 */
export function buildAutoPlayTimedFadeSchedule(
	input: AutoPlayTimedFadeInput
): AutoPlayCrossfadeCommand[] {
	const seconds = autoPlayTimedFadeSec(input.remaining_ms, input.bpm);
	const start = input.now_context_sec + STEP_LOOKAHEAD_S;
	const points = AUTO_PLAY_CROSSFADE_MAX_BARS + 1;
	const times = Array.from({ length: points }, (_, i) => start + (seconds * i) / (points - 1));
	const { start: xfStart, end: xfEnd } = _crossfaderTargets(
		input.crossfader,
		input.source_assign,
		input.follower_assign
	);
	return _fadeSteps(input, times, xfStart, xfEnd);
}

export function autoPlayCrossfadeDurationSec(input: AutoPlayCrossfadeBuildInput): number {
	const downbeats = downbeatsMsFromBeatTimes(input.outgoing_beats);
	if (downbeats.length < 2 || input.anchor === null) return 0;
	const fadeBars = resolveAutoPlayCrossfadeBars(
		input.mix_pair,
		input.outgoing_beats,
		input.anchor.position_ms
	);
	const startBar = barAt(downbeats, input.anchor.position_ms);
	return barSpanSec(downbeats, startBar, fadeBars, input.anchor.pitch);
}

export interface AutoPlayCrossfadeDispatchDeps {
	dispatch: (command: PerformanceCommand) => Promise<unknown>;
	forgetStep: (stepId: string) => void;
	contextNowSec: () => number;
	stillArmed: () => boolean;
}

/** Dispatches scheduled steps inside the engine's `at_context_sec` lookahead window. */
export function createAutoPlayCrossfadeDispatcher(deps: AutoPlayCrossfadeDispatchDeps) {
	let schedule: readonly AutoPlayCrossfadeCommand[] = [];
	let pendingIds: string[] = [];
	let timer: ReturnType<typeof setInterval> | null = null;
	let dispatchedThrough = -1;

	const dispatchDue = (): void => {
		if (!deps.stillArmed()) {
			cancel();
			return;
		}
		const now = deps.contextNowSec();
		for (let i = dispatchedThrough + 1; i < schedule.length; i += 1) {
			const step = schedule[i];
			if (step.at_context_sec - now > Math.min(STEP_LOOKAHEAD_S, MAX_SCHEDULE_AHEAD_S - 0.05))
				break;
			void deps.dispatch(step);
			pendingIds.push(step.step_id);
			dispatchedThrough = i;
		}
		if (dispatchedThrough >= schedule.length - 1) stopTimer();
	};

	const stopTimer = (): void => {
		if (timer !== null) {
			clearInterval(timer);
			timer = null;
		}
	};

	const cancel = (): void => {
		stopTimer();
		for (const id of pendingIds) deps.forgetStep(id);
		pendingIds = [];
		schedule = [];
		dispatchedThrough = -1;
	};

	return {
		start(next: readonly AutoPlayCrossfadeCommand[]): void {
			cancel();
			schedule = next;
			dispatchedThrough = -1;
			if (schedule.length === 0) return;
			dispatchDue();
			timer = setInterval(dispatchDue, 40);
		},
		cancel,
		pendingStepIds: (): readonly string[] => pendingIds
	};
}
