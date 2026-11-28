/**
 * MEMORY button target (CUES-15649): where a memory cue lands when the deck stores one.
 *
 * Mimics rekordbox MEMORY: with a loop engaged the loop is stored as a memory loop, start and
 * end; otherwise a point memory cue goes at the playhead, snapped to the grid when quantize
 * is on (off-grid positions are kept, as for hot cues). The route refuses a second cue within
 * 10 ms of one, so this never has to look at the stored cues.
 */

import { quantizeToNearestGridBeat } from './beat-sync-math';
import type { DeckState } from './deck-state-types';
import { engagedLoopForHotCue } from './hot-cue-loop';
import { effectiveQuantize } from '$lib/player/grid-features';

export interface MemoryCueTarget {
	in_ms: number;
	out_ms: number | null;
}

export function memoryCueTarget(deck: DeckState): MemoryCueTarget {
	if (deck.stable_id === null) throw new Error('memory cue: deck is not loaded');
	const loop = engagedLoopForHotCue(deck);
	if (loop !== null) return { in_ms: Math.round(loop.in_ms), out_ms: Math.round(loop.out_ms) };
	let ms = deck.position_ms;
	if (!Number.isFinite(ms) || ms < 0) throw new Error('memory cue: playhead position is unknown');
	const beats = deck.anlz?.beatgrid?.beats;
	if (effectiveQuantize(deck) && beats !== undefined) {
		ms = quantizeToNearestGridBeat(beats, ms / 1000, 1) * 1000;
	}
	return { in_ms: Math.round(ms), out_ms: null };
}
