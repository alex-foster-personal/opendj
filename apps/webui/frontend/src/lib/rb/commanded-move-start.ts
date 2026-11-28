import { runRamp, type RampRunOptions } from './agent-orders';
import { animateRampPayload, animateTargetOfKnobId, ANIMATE_CONTROLS } from './animate-expr';
import { pushToast } from '$lib/stores.svelte';
import { commandedRampExpr, type CommandedMove, type DialQueueAt } from './commanded-keys';
import { resolveDialQueueStart, resolveDialQueueStartInBeats } from './dial-queue-timing';
import { queryPerformanceState } from './performance-ipc.svelte';

const QUEUE_LABEL: Readonly<Record<DialQueueAt, string>> = {
	now: '',
	beat: ' at the next beat',
	bar: ' at the next bar',
	phrase: ' at the next phrase'
};

/**
 * DIALQ: the ramp expression and run options for one move. Beats on the master's grid while
 * the master plays with a grid; otherwise the same numbers as seconds (1 beat = 1 s).
 */
export function commandedGlideTiming(move: CommandedMove): {
	expr: string;
	options: Pick<RampRunOptions, 'startAtClockMs' | 'delayMs'>;
	unit: 'beats' | 'seconds';
} {
	const at = move.at ?? 'now';
	const state = queryPerformanceState();
	const master = state.master_deck === null ? null : state.decks[state.master_deck];
	const grid =
		master !== null && master.playing && master.beatgrid.length > 0 ? master.beatgrid : null;
	const start =
		move.inBeats === undefined
			? resolveDialQueueStart(at, master?.position_ms ?? 0, grid)
			: resolveDialQueueStartInBeats(move.inBeats, master?.position_ms ?? 0, grid);
	if (start.unit === 'seconds') {
		const ms = move.beats * 1000;
		return {
			expr: `${move.to} --over ${ms}ms`,
			options: { delayMs: start.delay_ms },
			unit: 'seconds'
		};
	}
	return {
		expr: commandedRampExpr(move),
		options: at === 'now' && move.inBeats === undefined ? {} : { startAtClockMs: start.start_ms },
		unit: 'beats'
	};
}

/** Start one ANIM-01 ramp per move; a control no ramp drives is reported to onRefused, not jumped. */
export function startCommandedGlides(
	moves: readonly CommandedMove[],
	onRefused: (id: string) => void
): void {
	for (const move of moves) {
		const target = animateTargetOfKnobId(move.controlId);
		if (target === null) {
			onRefused(move.controlId);
			continue;
		}
		const timing = commandedGlideTiming(move);
		const when =
			move.inBeats === undefined ? QUEUE_LABEL[move.at ?? 'now'] : ` in ${move.inBeats} beats`;
		const label = `${ANIMATE_CONTROLS[target.control].label}: ${timing.expr}${when}`;
		void runRamp(animateRampPayload(target.deck, target.control, timing.expr), {
			source: 'user-ui',
			label,
			...timing.options
		})
			.then((result) => {
				if (result.status === 'failed') {
					pushToast(
						`${label} - ${result.error}`,
						result.error?.startsWith('animation stopped:') ? 'info' : 'error'
					);
				}
			})
			.catch((error) => {
				const message = error instanceof Error ? error.message : String(error);
				pushToast(`${label} - ${message}`, 'error');
			});
	}
}
