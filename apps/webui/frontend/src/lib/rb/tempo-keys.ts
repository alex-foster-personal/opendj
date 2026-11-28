import { nextPitchRangeInCycle, type DeckId, type PitchRange } from '$lib/player/constants';
import type { TempoWrite } from './tempo-edit';

const FINE_STEP_PCT = 0.1;
const COARSE_STEP_PCT = 1.0;

export type TempoKeyAction =
	| { kind: 'tempo-step'; direction: 1 | -1; coarse: boolean }
	| { kind: 'tempo-reset' }
	| { kind: 'pitch-range-cycle' };

export interface TempoKeyDeck {
	deck: DeckId;
	loaded: boolean;
	pitch: number;
	range: PitchRange;
}

/** Percent off the original tempo for a ratio, float noise trimmed (1e-6). */
export function tempoPctFromRatio(ratio: number): number {
	const pct = (ratio - 1) * 100;
	return Math.round(pct * 1_000_000) / 1_000_000;
}

/** Next tempo percent for one key step, clamped to ±range; null when the clamp leaves it
 *  where it is (so a held or repeated key at the limit sends nothing). */
export function nextTempoPct(
	currentPct: number,
	direction: 1 | -1,
	coarse: boolean,
	rangePct: number
): number | null {
	const step = coarse ? COARSE_STEP_PCT : FINE_STEP_PCT;
	const raw = Math.round((currentPct + direction * step) * 1000) / 1000;
	const clamped = Math.max(-rangePct, Math.min(rangePct, raw));
	if (Math.abs(clamped - currentPct) < 1e-9) return null;
	return clamped;
}

/** The next range after `current` (6 -> 10 -> 16 -> WIDE -> 6, DECKCTL-16903). A range
 *  that cannot hold the tempo is still taken: the engine clamps the tempo to its edge. */
export function nextPitchRange(current: PitchRange): PitchRange {
	return nextPitchRangeInCycle(current);
}

/** The one command a tempo key sends for this deck, or null (no deck, empty deck,
 *  clamped, already at 0). */
export function tempoKeyCommand(
	action: TempoKeyAction,
	deck: TempoKeyDeck | null
): TempoWrite | null {
	if (deck === null || !deck.loaded) return null;
	const pct = tempoPctFromRatio(deck.pitch);
	switch (action.kind) {
		case 'tempo-step': {
			const next = nextTempoPct(pct, action.direction, action.coarse, deck.range);
			if (next === null) return null;
			return { type: 'tempo', deck: deck.deck, ratio: 1 + next / 100 };
		}
		case 'tempo-reset':
			if (Math.abs(deck.pitch - 1) < 1e-9) return null;
			return { type: 'tempo', deck: deck.deck, ratio: 1 };
		case 'pitch-range-cycle': {
			return { type: 'pitch_range', deck: deck.deck, range: nextPitchRange(deck.range) };
		}
		default: {
			const _exhaustive: never = action;
			return _exhaustive;
		}
	}
}
