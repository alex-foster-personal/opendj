/**
 * DECKUX-16904 CUE hold-to-preview (cue sampler, rekordbox / CDJ parity, mimicked). While a deck is paused, holding
 * CUE plays from the cue point; release returns the playhead to the cue point and pauses. Composes the engine's
 * existing pressCue and play calls through CueHoldPort. Never import audio-engine.svelte.ts or
 * performance-ipc.svelte.ts here (frontend.import_cycles slack is 0): performance-ipc passes the port in.
 */
import type { DeckId } from '$lib/player/constants';
import type { DeckState } from '$lib/rb/deck-state-types';

/** A CUE pointer press held at least this long is a hold (cue_hold), shorter is today's click (cue). */
export const CUE_HOLD_MS = 250;

export interface CueHoldPort {
	/** Live DeckState proxy (getDeckState). */
	deckState(deck: DeckId): DeckState;
	/** engine.pressCue: paused jumps to (or sets) the cue; playing returns to the cue and pauses. */
	pressCue(deck: DeckId, pressT0Ms?: number): Promise<void>;
	/** engine.play: start transport from the current playhead. */
	play(deck: DeckId, pressT0Ms?: number): Promise<void>;
}

/** The stable_id of the track each deck's active hold started on; absent when no hold is active. */
const _holds = new Map<DeckId, string>();

export function cueHoldActive(deck: DeckId): boolean {
	return _holds.has(deck);
}

/** Test hook: forget every active hold. */
export function resetCueHolds(): void {
	_holds.clear();
}

export async function cueHoldStart(
	port: CueHoldPort,
	deck: DeckId,
	pressT0Ms?: number
): Promise<void> {
	const st = port.deckState(deck);
	if (st.stable_id === null)
		throw new Error(`Deck ${deck} is empty - load a track before cue hold`);
	// A repeated held:true for the same track is a no-op: the hold itself made the deck play.
	if (_holds.get(deck) === st.stable_id) return;
	if (st.playing)
		throw new Error(`cue_hold: deck ${deck} is playing - hold CUE only from a paused deck`);
	_holds.set(deck, st.stable_id);
	try {
		await port.pressCue(deck, pressT0Ms);
		await port.play(deck, pressT0Ms);
	} catch (error) {
		_holds.delete(deck);
		throw error;
	}
}

/** Release is safe after the track ended (seek to cue, stays paused) or after an unload / reload (does nothing). */
export async function cueHoldRelease(
	port: CueHoldPort,
	deck: DeckId,
	pressT0Ms?: number
): Promise<void> {
	const heldStableId = _holds.get(deck);
	if (heldStableId === undefined) return;
	_holds.delete(deck);
	const st = port.deckState(deck);
	if (st.stable_id === null || st.stable_id !== heldStableId) return;
	await port.pressCue(deck, pressT0Ms);
}

/** What a CUE pointer press resolves to: today's click, or a hold start then its release. */
export interface CuePressHandlers {
	click(pressT0Ms: number): Promise<void>;
	hold(held: boolean, pressT0Ms: number): Promise<void>;
}

export interface CuePressGesture {
	/** Pointer down; only a paused deck arms the hold, a long press on a playing deck stays a click. */
	down(pressT0Ms: number, paused: boolean): void;
	/** Pointer up: releases a hold, or clicks a press shorter than CUE_HOLD_MS. */
	up(releaseT0Ms: number): Promise<void>;
	/** Pointer cancel / lost capture: releases a hold, never clicks. */
	cancel(releaseT0Ms: number): Promise<void>;
}

export function cuePressGesture(handlers: CuePressHandlers): CuePressGesture {
	let phase: 'idle' | 'pressed' | 'holding' = 'idle';
	let timer: ReturnType<typeof setTimeout> | undefined;
	let downT0Ms = 0;

	async function end(releaseT0Ms: number, click: boolean): Promise<void> {
		clearTimeout(timer);
		const ended = phase;
		phase = 'idle';
		if (ended === 'holding') await handlers.hold(false, releaseT0Ms);
		else if (ended === 'pressed' && click) await handlers.click(downT0Ms);
	}

	return {
		down(pressT0Ms, paused) {
			clearTimeout(timer);
			phase = 'pressed';
			downT0Ms = pressT0Ms;
			if (!paused) return;
			timer = setTimeout(() => {
				phase = 'holding';
				void handlers.hold(true, downT0Ms);
			}, CUE_HOLD_MS);
		},
		up: (releaseT0Ms) => end(releaseT0Ms, true),
		cancel: (releaseT0Ms) => end(releaseT0Ms, false)
	};
}
