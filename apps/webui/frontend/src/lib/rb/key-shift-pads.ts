/**
 * Key Shift pad mode (DECKUX-15649b): the eight performance pads as key shifts in semitones.
 *
 * Mimics the rekordbox KEY SHIFT pad mode: pads A-C shift the playing key down 3, 2 and 1
 * semitones, D resets it to the original key, and E-H shift it up 1, 2, 3 and 4 semitones.
 * Each pad sends the existing absolute `key_shift` command, and the lit pad is read from the
 * deck's `key_shift_semitones`, so a shift made anywhere else lights the matching pad.
 */

import type { DeckId } from './deck-id';

export interface KeyShiftPad {
	slot: 'A' | 'B' | 'C' | 'D' | 'E' | 'F' | 'G' | 'H';
	semitones: number;
}

export const KEY_SHIFT_PADS: readonly KeyShiftPad[] = [
	{ slot: 'A', semitones: -3 },
	{ slot: 'B', semitones: -2 },
	{ slot: 'C', semitones: -1 },
	{ slot: 'D', semitones: 0 },
	{ slot: 'E', semitones: 1 },
	{ slot: 'F', semitones: 2 },
	{ slot: 'G', semitones: 3 },
	{ slot: 'H', semitones: 4 }
];

/** The label on a pad: `RESET` for 0, else the signed semitone count, e.g. `-2` or `+4`. */
export function keyShiftPadLabel(semitones: number): string {
	if (semitones === 0) return 'RESET';
	return semitones > 0 ? `+${semitones}` : String(semitones);
}

/** True when the deck's current key shift is this pad's value (the pad is lit). */
export function keyShiftPadLit(currentSemitones: number, semitones: number): boolean {
	return currentSemitones === semitones;
}

/** The typed performance command a pad press sends. */
export function keyShiftPadCommand(
	deck: DeckId,
	semitones: number
): { type: 'key_shift'; deck: DeckId; semitones: number } {
	if (!KEY_SHIFT_PADS.some((pad) => pad.semitones === semitones)) {
		throw new RangeError(`key shift pad semitones must be one of -3 to +4; got ${semitones}`);
	}
	return { type: 'key_shift', deck, semitones };
}
