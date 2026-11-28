/**
 * Fader Start (MIXUX-15649): rekordbox Preferences, Mixer, Fader Start, per channel.
 *
 * With Fader Start on for a channel, opening its fader from zero plays the paused deck from its
 * cue point, and closing it to zero on a playing deck sends CUE (back to the cue point, paused).
 * A move that does not cross zero does nothing, and a paused deck that is not at its cue point
 * does not start. The per-deck switch persists in its own localStorage key; agents set it with
 * the typed `fader_start` command (performance-ipc) and the settings row writes the same store.
 * Default off on every channel.
 */
import type { DeckId } from './deck-id';

export const FADER_START_STORAGE_KEY = 'opendj.fader_start.v1';
/** A paused deck within this many ms of its cue point counts as cued. */
export const FADER_START_CUE_TOLERANCE_MS = 10;

type FaderStartByDeck = Record<DeckId, boolean>;

function _read(): FaderStartByDeck {
	const off: FaderStartByDeck = { 1: false, 2: false, 3: false, 4: false };
	if (typeof localStorage === 'undefined') return off;
	const raw = localStorage.getItem(FADER_START_STORAGE_KEY);
	if (raw === null) return off;
	const parsed: unknown = JSON.parse(raw);
	if (typeof parsed !== 'object' || parsed === null) {
		throw new Error(`${FADER_START_STORAGE_KEY}: malformed blob - clear the key to recover`);
	}
	for (const deck of [1, 2, 3, 4] as const) {
		const value = (parsed as Record<string, unknown>)[String(deck)];
		if (value === undefined) continue;
		if (typeof value !== 'boolean') {
			throw new Error(
				`${FADER_START_STORAGE_KEY}: deck ${deck} is not a boolean - clear the key to recover`
			);
		}
		off[deck] = value;
	}
	return off;
}

const enabled: FaderStartByDeck = $state(_read());

export function faderStartEnabled(deck: DeckId): boolean {
	return enabled[deck];
}

export function setFaderStart(deck: DeckId, on: boolean): void {
	enabled[deck] = on;
	if (typeof localStorage !== 'undefined') {
		localStorage.setItem(FADER_START_STORAGE_KEY, JSON.stringify({ ...enabled }));
	}
}

export interface FaderStartInput {
	enabled: boolean;
	before: number;
	after: number;
	playing: boolean;
	loaded: boolean;
	positionMs: number;
	cueMs: number | null;
}

/** The transport command a fader move implies: 'play', 'cue' or null for none. */
export function faderStartAction(input: FaderStartInput): 'play' | 'cue' | null {
	if (!input.enabled || !input.loaded) return null;
	if (input.before <= 0 && input.after > 0) {
		if (input.playing) return null;
		const cue = input.cueMs ?? 0;
		return Math.abs(input.positionMs - cue) <= FADER_START_CUE_TOLERANCE_MS ? 'play' : null;
	}
	if (input.before > 0 && input.after <= 0) return input.playing ? 'cue' : null;
	return null;
}
