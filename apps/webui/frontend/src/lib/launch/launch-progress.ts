/**
 * Launch progress: real boot milestones, their weights, the glass level, and
 * the lift and skip rules (OPS-10 / OPS-33 amended Mon 16 Nov 2026).
 *
 * No fake timers: every milestone is a signal the page already has (a
 * response arrived, a promise settled). The launch screen's glass reads at
 * most LAUNCH_LIFT_LEVEL when it lifts, because the full index, the sampler
 * and OJ are still on their way; a small glass in the top bar fills the rest.
 * Pure: no DOM, no timers, no $state.
 */
import { LAUNCH_NO_ENGINE_ESCAPE_MS, LAUNCH_NO_ROWS_ESCAPE_MS } from './launch-timing';

export type LaunchMilestoneId =
	| 'engine_origin'
	| 'engine_health'
	| 'ui_prefs'
	| 'library_rows'
	| 'library_index'
	| 'sampler'
	| 'oj';

/** `not_needed`: this boot never loads it (a route with no sampler, say), so it is left out of the level. */
export type MilestoneState = 'pending' | 'done' | 'not_needed';

export type LaunchMilestones = Record<LaunchMilestoneId, MilestoneState>;

/** Milestones the launch screen waits for; it lifts on the last of these. */
export const PRE_LIFT_MILESTONES: readonly LaunchMilestoneId[] = [
	'engine_origin',
	'engine_health',
	'ui_prefs',
	'library_rows'
];

/** Milestones the small glass waits for after the lift. */
export const POST_LIFT_MILESTONES: readonly LaunchMilestoneId[] = [
	'library_index',
	'sampler',
	'oj'
];

export const MILESTONE_WEIGHTS: Readonly<Record<LaunchMilestoneId, number>> = {
	engine_origin: 0.05,
	engine_health: 0.1,
	ui_prefs: 0.1,
	library_rows: 0.35,
	library_index: 0.2,
	sampler: 0.1,
	oj: 0.1
};

/** Plain words for the small glass's "still loading" list. */
export const MILESTONE_LABELS: Readonly<Record<LaunchMilestoneId, string>> = {
	engine_origin: 'Engine address',
	engine_health: 'Engine',
	ui_prefs: 'Your settings',
	library_rows: 'Library',
	library_index: 'Full library',
	sampler: 'Sampler',
	oj: 'OJ'
};

/** The launch screen's glass level when it lifts: not full, the rest is still loading. */
export const LAUNCH_LIFT_LEVEL = 0.6;

export function initialMilestones(): LaunchMilestones {
	return {
		engine_origin: 'pending',
		engine_health: 'pending',
		ui_prefs: 'pending',
		library_rows: 'pending',
		library_index: 'pending',
		sampler: 'not_needed',
		oj: 'pending'
	};
}

function _doneShare(milestones: LaunchMilestones, ids: readonly LaunchMilestoneId[]): number {
	let total = 0;
	let done = 0;
	for (const id of ids) {
		const state = milestones[id];
		if (state === 'not_needed') continue;
		total += MILESTONE_WEIGHTS[id];
		if (state === 'done') done += MILESTONE_WEIGHTS[id];
	}
	return total === 0 ? 1 : done / total;
}

/** 0 to LAUNCH_LIFT_LEVEL: what the launch screen's glass shows. */
export function launchScreenLevel(milestones: LaunchMilestones): number {
	return LAUNCH_LIFT_LEVEL * _doneShare(milestones, PRE_LIFT_MILESTONES);
}

/** 0 to 1: the whole boot, what the small glass shows after the lift. */
export function bootGlassLevel(milestones: LaunchMilestones): number {
	return (
		launchScreenLevel(milestones) +
		(1 - LAUNCH_LIFT_LEVEL) * _doneShare(milestones, POST_LIFT_MILESTONES)
	);
}

/** Milestones still loading, in boot order. */
export function pendingMilestones(milestones: LaunchMilestones): LaunchMilestoneId[] {
	return [...PRE_LIFT_MILESTONES, ...POST_LIFT_MILESTONES].filter(
		(id) => milestones[id] === 'pending'
	);
}

/** Skip is honoured only once the engine has answered. */
export function launchSkipAllowed(milestones: LaunchMilestones): boolean {
	return milestones.engine_health === 'done';
}

/** The few plain words the launch screen shows about what it waits for. */
export function launchWaitingFor(milestones: LaunchMilestones): string | null {
	if (milestones.engine_health !== 'done') return 'Waiting for the engine to start';
	if (milestones.library_rows !== 'done') return 'Loading your library';
	return null;
}

export type LaunchLiftReason = 'ready' | 'skipped' | 'no_rows_timeout' | 'no_engine_timeout';

export interface LaunchLiftInput {
	/** ms since the overlay mounted */
	elapsedMs: number;
	/** beats 1 to 3 length for this launch (0 under reduced motion) */
	beatsMs: number;
	milestones: LaunchMilestones;
	/** ms since mount at which the engine first answered, or null */
	engineAnsweredAtMs: number | null;
	skipRequested: boolean;
}

/** Why the launch screen lifts now, or null while it should stay up. */
export function launchLiftReason(input: LaunchLiftInput): LaunchLiftReason | null {
	const { elapsedMs, beatsMs, milestones, engineAnsweredAtMs, skipRequested } = input;
	if (skipRequested && launchSkipAllowed(milestones)) return 'skipped';
	if (milestones.library_rows === 'done' && elapsedMs >= beatsMs) return 'ready';
	if (engineAnsweredAtMs !== null && elapsedMs - engineAnsweredAtMs >= LAUNCH_NO_ROWS_ESCAPE_MS) {
		return 'no_rows_timeout';
	}
	if (engineAnsweredAtMs === null && elapsedMs >= LAUNCH_NO_ENGINE_ESCAPE_MS)
		return 'no_engine_timeout';
	return null;
}

/** When to look again (ms since mount), so the controller sets one timer, never a frame loop. */
export function launchNextCheckMs(input: LaunchLiftInput): number | null {
	if (launchLiftReason(input) !== null) return null;
	const candidates: number[] = [];
	if (input.elapsedMs < input.beatsMs) candidates.push(input.beatsMs);
	if (input.engineAnsweredAtMs !== null) {
		candidates.push(input.engineAnsweredAtMs + LAUNCH_NO_ROWS_ESCAPE_MS);
	} else if (input.engineAnsweredAtMs === null) {
		candidates.push(LAUNCH_NO_ENGINE_ESCAPE_MS);
	}
	return Math.min(...candidates);
}
