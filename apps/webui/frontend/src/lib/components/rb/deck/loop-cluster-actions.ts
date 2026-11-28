/**
 * Loop cluster pure command-construction + enablement/tooltip logic, split
 * out of LoopCluster.svelte's script (a distinct concern from the button
 * markup and wiring - none of this touches the DOM or the deck prop
 * callbacks, it only computes what the component should show or send).
 * Plain functions over explicit inputs so they stay unit-testable without
 * mounting the component.
 */
import type { AnlzBeat } from '$lib/rb/anlz-types';
import type { DeckState } from '$lib/rb/deck-state-types';
import {
	GRID_PENDING_TIP,
	beatSyncInertTip,
	deckHasPhaseCapableBeatGrid,
	ownBeatgridPending
} from '$lib/player/grid-features';
import { beatLoopFitsWithinDuration, resizedLoopRangeMs } from '$lib/player/transport/loops';
import {
	BPM_ESTIMATE_TIP,
	canEstimateBeatLoop,
	planBeatLoop
} from '$lib/player/transport/beat-loop-plan';

/** Which side of the loop stays fixed while resizing, from click modifiers:
 * plain click keeps loop-in fixed (existing behaviour), shift-click keeps
 * loop-out fixed and moves loop-in instead, option/alt-click keeps the
 * midpoint fixed and moves both ends by half the change (Photoshop-style
 * centered transform). Both held is alt/option wins. */
export function resizeAnchorOf(event: MouseEvent): 'start' | 'end' | 'center' {
	if (event.altKey) return 'center';
	if (event.shiftKey) return 'end';
	return 'start';
}

/** The onEngage(beats, startMs) args a halve/double resize should send to
 * reapply `beatLength` against the live loop, anchored per `anchor`. Null
 * when there is no live loop to resize, or (end/center anchors) when the
 * grid does not have enough beats either side of the anchor to split at
 * this length - same "does it fit from here" guard as
 * beatLoopFitsWithinDuration, just computed lazily since it depends on
 * which modifier was held at click time rather than on render. */
export function reapplyEngageArgs(args: {
	anchor: 'start' | 'end' | 'center';
	deck: DeckState;
	gridBeats: readonly AnlzBeat[];
	beatLength: number;
	allowEstimate?: boolean;
}): { beats: number; startMs?: number } | null {
	const { anchor, deck, gridBeats, beatLength, allowEstimate = true } = args;
	if (deck.loop === null || deck.duration_ms === null) return null;
	try {
		let startMs = deck.loop.in_ms;
		if (anchor !== 'start') {
			if (canEstimateBeatLoop(deck, allowEstimate)) {
				const estimate = planBeatLoop(deck, beatLength, 0, allowEstimate);
				if (estimate.kind === 'refused') return null;
				const span = estimate.range.out_ms - estimate.range.in_ms;
				startMs =
					anchor === 'end'
						? deck.loop.out_ms - span
						: (deck.loop.in_ms + deck.loop.out_ms - span) / 2;
			} else {
				startMs = resizedLoopRangeMs(
					gridBeats,
					deck.loop,
					beatLength,
					anchor,
					deck.duration_ms
				).in_ms;
			}
		}
		const plan = planBeatLoop(deck, beatLength, startMs, allowEstimate);
		if (plan.kind === 'refused' || plan.range.out_ms > deck.duration_ms) return null;
		return { beats: beatLength, startMs };
	} catch {
		return null;
	}
}

/** The onEngage(beats, startMs) args that reissue the live loop's own beat
 * length + in point unchanged. The engine recognises the exact match as a
 * restart rather than a no-op re-engage: it jumps the playhead back to
 * loop-in and keeps looping. Null when there is no engaged exact-beat-count
 * loop to restart. */
export function restartEngageArgs(deck: DeckState): { beats: number; startMs: number } | null {
	if (deck.loop === null || deck.loop.beat_length === null) return null;
	return { beats: deck.loop.beat_length, startMs: deck.loop.in_ms };
}

/** A choice is engageable when `n` beats actually fit from the loop
 * anchor (the engaged loop's in point, or the live position otherwise)
 * AND end at or before the decoded duration - not merely when the total
 * grid is longer than `n`, which can be true with fewer than `n` beats
 * left ahead near the end of a track, or true only because the engine
 * would silently clip the engaged loop shorter than `n` beats.
 *
 * The currently engaged length is always choosable regardless of that
 * fit check: a loop engaged by another surface (e.g. a direct
 * `beat_loop` command) can report a `beat_length` the grid's own fit
 * math would refuse, since the engine clips the endpoint to duration
 * rather than rejecting it. Without this exception that choice renders
 * `selected` but `disabled`, and the disengage branch of choosing it
 * becomes unreachable - there is no way to exit that loop from here. */
export function canChooseInterval(args: {
	n: number;
	pending: boolean;
	deck: DeckState;
	engaged: boolean;
	engagedIntervalLength: number | null;
	gridBeats: readonly AnlzBeat[];
	allowEstimate?: boolean;
}): boolean {
	const {
		n,
		pending,
		deck,
		engaged,
		engagedIntervalLength,
		gridBeats,
		allowEstimate = true
	} = args;
	if (pending || deck.stable_id === null) return false;
	if (engagedIntervalLength === n) return true;
	const startMs = engaged && deck.loop !== null ? deck.loop.in_ms : undefined;
	const plan = planBeatLoop(deck, n, startMs, allowEstimate);
	if (plan.kind === 'refused' || deck.duration_ms === null) return false;
	return plan.kind === 'bpm-estimate'
		? plan.range.out_ms <= deck.duration_ms
		: beatLoopFitsWithinDuration(
				gridBeats,
				deck.position_ms,
				n,
				deck.duration_ms,
				plan.range.in_ms
			);
}

export function intervalChoiceTip(args: {
	n: number;
	pending: boolean;
	deck: DeckState;
	gridBeatCount: number;
	engagedIntervalLength: number | null;
	canChoose: boolean;
	allowEstimate?: boolean;
}): string {
	const {
		n,
		pending,
		deck,
		gridBeatCount,
		engagedIntervalLength,
		canChoose,
		allowEstimate = true
	} = args;
	if (pending) return 'deck command pending';
	if (deck.stable_id === null) return 'no track loaded';
	if (engagedIntervalLength === n && canChoose) return 'exit loop';
	if (canEstimateBeatLoop(deck, allowEstimate)) {
		return canChoose
			? `loop ${n} beats - ${BPM_ESTIMATE_TIP}`
			: `${n} estimated beats do not fit from here`;
	}
	if (gridBeatCount === 0 && ownBeatgridPending(deck.anlz)) return GRID_PENDING_TIP;
	if (gridBeatCount === 0) return 'track has no beatgrid - beat loop unavailable';
	if (!deckHasPhaseCapableBeatGrid(deck)) return beatSyncInertTip(deck);
	if (!canChoose) return `${n} beatgrid beats do not fit from here`;
	if (engagedIntervalLength === n) return 'exit loop';
	return `loop ${n} beats`;
}

export function loopDisabledTip(args: {
	pending: boolean;
	deck: DeckState;
	beatLength: number;
	allowEstimate?: boolean;
}): string {
	const { pending, deck, beatLength, allowEstimate = true } = args;
	if (pending) return 'deck command pending';
	if (deck.stable_id === null) return 'no track loaded';
	if (canEstimateBeatLoop(deck, allowEstimate)) {
		return planBeatLoop(deck, beatLength, undefined, allowEstimate).kind === 'refused'
			? `${beatLength} estimated beats do not fit from here`
			: BPM_ESTIMATE_TIP;
	}
	if (ownBeatgridPending(deck.anlz)) return GRID_PENDING_TIP;
	if (deck.anlz === null || deck.anlz.beatgrid.beats.length === 0) {
		return 'track has no beatgrid - beat loop unavailable';
	}
	if (!deckHasPhaseCapableBeatGrid(deck)) return beatSyncInertTip(deck);
	if (deck.anlz.beatgrid.beats.length <= beatLength) {
		return `beatgrid has too few beats for a ${beatLength}-beat loop`;
	}
	return '';
}

export function loopRestartTip(args: {
	pending: boolean;
	engaged: boolean;
	canRestart: boolean;
	deck: DeckState;
}): string {
	const { pending, engaged, canRestart, deck } = args;
	if (canRestart) return 'restart loop: jump back to the loop start and keep looping';
	if (pending) return 'deck command pending';
	if (!deckHasPhaseCapableBeatGrid(deck)) return beatSyncInertTip(deck);
	if (!engaged) return 'engage a loop first - there is nothing to restart';
	return 'restart unavailable - this loop is not an exact beat-count loop';
}

export function safetyLoopTip(args: { pending: boolean; canSaveSafety: boolean }): string {
	const { pending, canSaveSafety } = args;
	if (canSaveSafety) return 'save the engaged loop as this deck armed safety loop';
	if (pending) return 'deck command pending';
	return 'engage a loop first - there is nothing to save';
}

export interface ManualLoopButtons {
	inLit: boolean;
	outLit: boolean;
	reloopAvailable: boolean;
	reloopLabel: 'EXIT' | 'RELOOP';
	canIn: boolean;
	canOut: boolean;
	canReloop: boolean;
	inTip: string;
	outTip: string;
	reloopTip: string;
}

const LOAD_FIRST_TIP = 'load a track first - nothing to loop';
const PENDING_TIP = 'deck command pending';

export function manualLoopButtons(args: { deck: DeckState; pending: boolean }): ManualLoopButtons {
	const { deck, pending } = args;
	const engaged = deck.loop !== null && deck.loop.engaged;
	const hasPendingIn = deck.pending_loop_in_ms !== null;
	const hasLast = deck.last_loop !== null;
	const unloaded = deck.stable_id === null;

	if (unloaded) {
		return {
			inLit: false,
			outLit: false,
			reloopAvailable: false,
			reloopLabel: 'RELOOP',
			canIn: false,
			canOut: false,
			canReloop: false,
			inTip: LOAD_FIRST_TIP,
			outTip: LOAD_FIRST_TIP,
			reloopTip: LOAD_FIRST_TIP
		};
	}

	if (pending) {
		return {
			inLit: hasPendingIn,
			outLit: engaged,
			reloopAvailable: engaged || hasLast,
			reloopLabel: engaged ? 'EXIT' : 'RELOOP',
			canIn: false,
			canOut: false,
			canReloop: false,
			inTip: PENDING_TIP,
			outTip: PENDING_TIP,
			reloopTip: PENDING_TIP
		};
	}

	const canOut = hasPendingIn;
	const canReloop = engaged || hasLast;
	const inBase =
		'loop in: mark the loop start at the playhead' +
		(deck.quantize_enabled ? ' (snaps to the Q grid)' : '');
	return {
		inLit: hasPendingIn,
		outLit: engaged,
		reloopAvailable: canReloop,
		reloopLabel: engaged ? 'EXIT' : 'RELOOP',
		canIn: true,
		canOut,
		canReloop,
		inTip: inBase,
		outTip: canOut ? 'loop out: end the loop here and start looping' : 'press LOOP IN first',
		reloopTip: engaged
			? 'exit the loop'
			: canReloop
				? 'reloop: re-engage the last loop from its start'
				: 'no previous loop on this track'
	};
}
