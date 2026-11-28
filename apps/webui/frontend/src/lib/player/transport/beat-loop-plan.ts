/** Loop-specific policy. Pending own analysis permits explicit BPM-duration
 * loops without lending their estimate to quantize, Beat Sync, or grid trust. */
import type { DeckState } from '$lib/rb/deck-state-types';
import { ownBeatgridPending } from '$lib/player/grid-features';
import { requirePhaseCapableBeatGrid } from '$lib/player/beatgrid-resync-guards';
import { exactBeatLoopRangeMs, freshFourBeatAnchorMs } from './loops';

export const BPM_ESTIMATE_TIP = 'BPM estimate - beatgrid analysing';

export type BeatLoopRange = {
	in_ms: number;
	out_ms: number;
	bpm_estimate?: { bpm: number };
};

/** Refusals have no endpoints: callers must inspect the kind before scheduling. */
export type BeatLoopPlan =
	| { kind: 'measured-grid'; range: BeatLoopRange & { bpm_estimate?: never } }
	| { kind: 'bpm-estimate'; range: BeatLoopRange & { bpm_estimate: { bpm: number } } }
	| { kind: 'refused'; reason: string };

/** Runtime support is explicit at UI boundaries; only Web Audio executes estimates. */
export function canEstimateBeatLoop(deck: DeckState, allowEstimate = true): boolean {
	return (
		allowEstimate &&
		deck.stable_id !== null &&
		ownBeatgridPending(deck.anlz) &&
		deck.anlz?.beatgrid.beats.length === 0 &&
		deck.bpm !== null &&
		Number.isFinite(deck.bpm) &&
		deck.bpm > 0 &&
		deck.duration_ms !== null &&
		Number.isFinite(deck.duration_ms) &&
		deck.duration_ms > 0
	);
}

/** A real grid retains measured timing and preceding-downbeat behavior.
 * An estimate uses the DJ's anchor as-is, in source time (pitch is scheduled
 * elsewhere), and refuses a shortened range at the decoded audio boundary. */
export function planBeatLoop(
	deck: DeckState,
	beatCount: number,
	startMs?: number,
	allowEstimate = true
): BeatLoopPlan {
	if (!Number.isFinite(beatCount) || beatCount <= 0) {
		return { kind: 'refused', reason: `beatCount must be finite and positive, got ${beatCount}` };
	}
	const anchorMs = startMs ?? deck.position_ms;
	if (!Number.isFinite(anchorMs) || anchorMs < 0) {
		return {
			kind: 'refused',
			reason: `loop anchor must be a finite non-negative number, got ${anchorMs}`
		};
	}
	const retained = deck.loop;
	if (
		allowEstimate &&
		retained?.engaged &&
		retained.bpm_estimate !== undefined &&
		retained.beat_length === beatCount &&
		startMs === retained.in_ms
	) {
		return {
			kind: 'bpm-estimate',
			range: {
				in_ms: retained.in_ms,
				out_ms: retained.out_ms,
				bpm_estimate: { ...retained.bpm_estimate }
			}
		};
	}
	if (canEstimateBeatLoop(deck, allowEstimate)) {
		const bpm = deck.bpm!;
		const out_ms = anchorMs + (beatCount * 60_000) / bpm;
		if (!Number.isFinite(out_ms) || out_ms <= anchorMs || out_ms > deck.duration_ms!) {
			return {
				kind: 'refused',
				reason: `BPM-estimated loop exceeds decoded duration ${deck.duration_ms}ms`
			};
		}
		return { kind: 'bpm-estimate', range: { in_ms: anchorMs, out_ms, bpm_estimate: { bpm } } };
	}
	try {
		const grid = requirePhaseCapableBeatGrid(deck, 'engageBeatLoop');
		const measuredAnchor =
			beatCount === 4 && startMs === undefined
				? freshFourBeatAnchorMs(
						grid,
						deck.position_ms,
						deck.anlz?.beatgrid.bar_phase_untrusted === true
					)
				: startMs;
		return {
			kind: 'measured-grid',
			range: exactBeatLoopRangeMs(grid, deck.position_ms, beatCount, measuredAnchor)
		};
	} catch (error) {
		if (!(error instanceof Error)) throw error;
		return { kind: 'refused', reason: error.message };
	}
}
