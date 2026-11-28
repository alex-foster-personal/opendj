/**
 * Pure scheduler machine for transport revisions (#11130 part 1).
 *
 * `step(state, event) -> { state, effects }` owns what the engine scheduler
 * keeps today as loose per-deck fields: the desired command, revision
 * allocation, the safety horizon, the one scheduled segment, and supersession.
 * Effects are a typed union an audio adapter carries out; the machine itself
 * has no engine, rune or Web Audio import, so every rule here is checkable
 * without an AudioContext.
 *
 * Rules:
 * - every accepted command takes the next revision, strictly increasing; a
 *   refused command takes none;
 * - a command lands no earlier than the safety horizon
 *   (`safeTransportScheduleTime`), and a command that supersedes a pending
 *   segment lands no later than it (`supersedingScheduleTime`);
 * - only the newest revision may publish a position: a superseded segment that
 *   still reports as applied emits nothing.
 *
 * Wiring into `audio-engine.svelte.ts` is part 3; loop projection and natural
 * end are part 2.
 */

import { safeTransportScheduleTime, supersedingScheduleTime } from './schedule-math';

export type DesiredCommand =
	| { kind: 'play'; positionSec: number; tempoRatio: number }
	| { kind: 'pause'; positionSec: number }
	| { kind: 'seek'; positionSec: number };

export interface ScheduledSegment {
	revision: number;
	command: DesiredCommand;
	atContextTime: number;
}

export interface SchedulerState {
	/** The last revision handed out; 0 before the first accepted command. */
	revision: number;
	desired: { revision: number; command: DesiredCommand } | null;
	scheduled: ScheduledSegment | null;
}

export type SchedulerEvent =
	| {
			type: 'command';
			command: DesiredCommand;
			nowContextTime: number;
			processorLeadSec: number;
			/** Context time the caller asked for; null for "as soon as safe". */
			requestedContextTime: number | null;
	  }
	| { type: 'applied'; revision: number };

export type SchedulerEffect =
	| { kind: 'schedule'; segment: ScheduledSegment }
	| { kind: 'cancel'; revision: number }
	| { kind: 'publish-position'; revision: number; positionSec: number }
	| { kind: 'refuse'; reason: string };

export const SCHEDULER_IDLE: SchedulerState = { revision: 0, desired: null, scheduled: null };

function _refusal(command: DesiredCommand): string | null {
	if (!Number.isFinite(command.positionSec) || command.positionSec < 0) {
		return `${command.kind}: positionSec must be finite and non-negative, got ${command.positionSec}`;
	}
	if (command.kind === 'play' && !(Number.isFinite(command.tempoRatio) && command.tempoRatio > 0)) {
		return `play: tempoRatio must be finite and positive, got ${command.tempoRatio}`;
	}
	return null;
}

export function step(
	state: SchedulerState,
	event: SchedulerEvent
): { state: SchedulerState; effects: SchedulerEffect[] } {
	if (event.type === 'applied') {
		const scheduled = state.scheduled;
		if (scheduled === null || scheduled.revision !== event.revision) return { state, effects: [] };
		return {
			state: { ...state, scheduled: null },
			effects: [
				{
					kind: 'publish-position',
					revision: scheduled.revision,
					positionSec: scheduled.command.positionSec
				}
			]
		};
	}

	const reason = _refusal(event.command);
	if (reason !== null) return { state, effects: [{ kind: 'refuse', reason }] };

	const horizon = safeTransportScheduleTime(event.nowContextTime, event.processorLeadSec);
	const requested = Math.max(event.requestedContextTime ?? horizon, horizon);
	const pending = state.scheduled;
	const atContextTime = supersedingScheduleTime(
		requested,
		pending === null ? null : pending.atContextTime,
		horizon
	);
	const revision = state.revision + 1;
	const segment: ScheduledSegment = { revision, command: event.command, atContextTime };
	const effects: SchedulerEffect[] =
		pending === null ? [] : [{ kind: 'cancel', revision: pending.revision }];
	effects.push({ kind: 'schedule', segment });
	return {
		state: { revision, desired: { revision, command: event.command }, scheduled: segment },
		effects
	};
}
