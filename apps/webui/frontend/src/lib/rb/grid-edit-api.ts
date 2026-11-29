/**
 * The deck grid buttons' engine calls (GRIDEDIT-6235c, -6235d): the SAME routes an
 * agent and `opendj track grid-edit` use, through the typed client, plus the
 * one re-read that moves every deck holding the track onto the edited grid.
 * The two HTTP calls live in beatgrid-fallback-api.ts, the other per-track
 * beatgrid client (not `$lib/api` or a new client importer: both fan-ins are
 * ratcheted).
 *
 * `runGridEdit` is the `grid_edit` performance command's body: the deck
 * buttons and an agent both reach it through the shared dispatcher in
 * performance-ipc.svelte.ts (via grid-edit-command), never directly.
 */

import { refetchAnlzCacheEntry } from '$lib/components/rb/wave/anlz-cache.svelte';
import {
	currentGridEdit,
	gridBpmWriteUnavailableReason,
	gridEditUnavailableReason,
	type AnlzData,
	type GridEditIntent
} from './grid-edit';
import {
	createEventRefresher,
	createGridEditQueue,
	type EventRefresher,
	type GridEditPorts,
	type GridEditQueue,
	type GridEditQueueIntent
} from './grid-edit-queue';
import { nudgeGridEdit, putGridEditBpm, resetGridEditPart, undoGridEdit } from './beatgrid-fallback-api';
import { isUsbTrackId } from './track-source';

/** Re-read the track's `/anlz` so every deck holding it moves onto the edited
 * grid (the same path a hot-cue save and a PARITY-02 source switch take). */
export const refreshTrackGrid = refetchAnlzCacheEntry;

export function gridEditPorts(): GridEditPorts {
	return {
		nudge: nudgeGridEdit,
		reset: resetGridEditPart,
		undo: undoGridEdit,
		bpm: putGridEditBpm,
		refresh: refreshTrackGrid
	};
}

// One queue for every deck: two decks holding the same track edit one stored
// grid, so their presses must serialize against each other.
let _queue: GridEditQueue | null = null;

export function gridEditQueue(): GridEditQueue {
	_queue ??= createGridEditQueue(gridEditPorts());
	return _queue;
}

/** The deck buttons' re-read on a `beatgrid_edit` event or a resync, one per
 * page, behind the same queue as the presses (GridEditButtons loads it lazily). */
export function gridEditEventRefresher(reportError: (message: string) => void): EventRefresher {
	return createEventRefresher(gridEditQueue(), refreshTrackGrid, reportError);
}

/** Applies one press to the grid of the track a deck holds; rejects with why
 * the deck cannot be edited, or with the engine's refusal. A `bpm` press
 * (issue #10118's tapped tempo, routed here by #16932) is the same PUT as
 * `opendj track grid-edit <id> bpm <bpm> <anchor_t>`: it keeps the grid line
 * nearest `anchor_t` (served seconds) in place and the edit's offset and
 * shift as the deck holds them, so only the tempo changes. */
export async function runGridEdit(
	stableId: string | null,
	anlz: AnlzData | null,
	intent: GridEditIntent,
	guard?: () => void
): Promise<void> {
	const usb = stableId !== null && isUsbTrackId(stableId);
	const unavailable =
		intent.kind === 'bpm'
			? gridBpmWriteUnavailableReason(stableId, anlz, usb)
			: gridEditUnavailableReason(stableId, anlz, usb);
	if (unavailable !== null || stableId === null || anlz === null) {
		throw new Error(`grid edit: ${unavailable ?? 'deck not ready'}`);
	}
	let op: GridEditQueueIntent;
	if (intent.kind === 'bpm') {
		const edit = currentGridEdit(anlz);
		op = { ...intent, offset_ms: edit?.offset_ms ?? 0, beat_shift: edit?.beat_shift ?? 0 };
	} else {
		op = intent;
	}
	await gridEditQueue().submit(stableId, anlz.beatgrid.source, op, guard);
}
