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
 * `audio-engine.svelte.ts` routes every transport schedule through `step()`
 * and applies its effects (#15373); the engine allocates no revision itself.
 * The schedule time is still resolved in `_scheduleDeckSerial` (LATENCY-03's
 * instrument test pins `effectiveWhen` there, with the ramp-tail exemption) and
 * handed in as `resolvedContextTime`, the seam a later move uses.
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
			/** A time the caller already resolved through supersedingScheduleTime (the
			 * engine's effectiveWhen, which carries the ramp-tail exemption). When set,
			 * the machine uses it verbatim after checking it is no earlier than the
			 * safety horizon. */
			resolvedContextTime?: number;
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
	const pending = state.scheduled;
	const resolved = event.resolvedContextTime;
	let atContextTime: number;
	let supersedesPending: boolean;
	if (resolved !== undefined) {
		if (!Number.isFinite(resolved) || resolved < horizon) {
			return {
				state,
				effects: [
					{
						kind: 'refuse',
						reason: `${event.command.kind}: resolvedContextTime ${resolved} is earlier than the safety horizon ${horizon}`
					}
				]
			};
		}
		atContextTime = resolved;
		// Same rule as the engine's pending filter: a pending segment that starts
		// no earlier than the new one is replaced by it.
		supersedesPending = pending !== null && pending.atContextTime >= atContextTime;
	} else {
		const requested = Math.max(event.requestedContextTime ?? horizon, horizon);
		atContextTime = supersedingScheduleTime(
			requested,
			pending === null ? null : pending.atContextTime,
			horizon
		);
		supersedesPending = pending !== null;
	}
	const revision = state.revision + 1;
	const segment: ScheduledSegment = { revision, command: event.command, atContextTime };
	const effects: SchedulerEffect[] =
		supersedesPending && pending !== null ? [{ kind: 'cancel', revision: pending.revision }] : [];
	effects.push({ kind: 'schedule', segment });
	return {
		state: { revision, desired: { revision, command: event.command }, scheduled: segment },
		effects
	};
}

/**
 * Carry out the effects of one `command` step for the engine and return the
 * segment it scheduled. `cancel` needs no extra work there: the superseded
 * segment is dropped from rt.pending after the processor ack, and
 * processor.schedule replaces it in the worklet. Anything else fails loudly.
 */
export function applySchedulerCommandEffects(
	effects: readonly SchedulerEffect[],
	label: string
): ScheduledSegment {
	let scheduled: ScheduledSegment | null = null;
	for (const effect of effects) {
		switch (effect.kind) {
			case 'schedule':
				scheduled = effect.segment;
				break;
			case 'cancel':
				break;
			case 'refuse':
				throw new Error(`${label} command refused: ${effect.reason}`);
			case 'publish-position':
				throw new Error(`${label} got publish-position on the command path`);
			default: {
				const _exhaustive: never = effect;
				throw new Error(`Unhandled scheduler effect: ${String(_exhaustive)}`);
			}
		}
	}
	if (scheduled === null) throw new Error(`${label} scheduler produced no segment`);
	return scheduled;
}
