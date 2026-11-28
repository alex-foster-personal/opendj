/**
 * Keyboard pad mode (DECKUX-15649c): the eight performance pads play one chosen hot cue at
 * eight pitches.
 *
 * Mimics the rekordbox KEYBOARD pad mode: the user picks a hot cue (sent as
 * `pad_keyboard_cue`), then pads A-H trigger it at -3, -2, -1, 0, +1, +2, +3 and +4
 * semitones. A press sends the existing absolute `key_shift` to the pad's offset first and
 * `hot_cue_trigger` for the chosen slot second, so the cue starts at the new pitch.
 */

import type { DeckId } from './deck-id';
import type { HotCue, HotCueSlot } from './hot-cue-types';

export interface KeyboardPad {
	slot: HotCueSlot;
	semitones: number;
}

export const KEYBOARD_PADS: readonly KeyboardPad[] = [
	{ slot: 'A', semitones: -3 },
	{ slot: 'B', semitones: -2 },
	{ slot: 'C', semitones: -1 },
	{ slot: 'D', semitones: 0 },
	{ slot: 'E', semitones: 1 },
	{ slot: 'F', semitones: 2 },
	{ slot: 'G', semitones: 3 },
	{ slot: 'H', semitones: 4 }
];

export const KEYBOARD_CUE_SLOTS: readonly HotCueSlot[] = KEYBOARD_PADS.map((pad) => pad.slot);

/** The label on a pad: the signed semitone offset, `0` for the cue's own key. */
export function keyboardPadLabel(semitones: number): string {
	return semitones > 0 ? `+${semitones}` : String(semitones);
}

/** Why the pads are inert for this chosen cue, or null when they can play. */
export function keyboardPadBlockedReason(
	hotCues: readonly HotCue[],
	chosen: HotCueSlot | null
): string | null {
	if (chosen === null) return 'pick a hot cue to play';
	return hotCues.some((cue) => cue.slot === chosen) ? null : `hot cue ${chosen} is empty`;
}

export type KeyboardPadCommand =
	| { type: 'key_shift'; deck: DeckId; semitones: number }
	| { type: 'hot_cue_trigger'; deck: DeckId; slot: HotCueSlot };

/** The typed commands a pad press sends, in order: the key shift, then the cue trigger. */
export function keyboardPadCommands(
	deck: DeckId,
	chosen: HotCueSlot,
	semitones: number
): [KeyboardPadCommand, KeyboardPadCommand] {
	if (!KEYBOARD_PADS.some((pad) => pad.semitones === semitones)) {
		throw new RangeError(`keyboard pad semitones must be one of -3 to +4; got ${semitones}`);
	}
	return [
		{ type: 'key_shift', deck, semitones },
		{ type: 'hot_cue_trigger', deck, slot: chosen }
	];
}

/** The typed command that picks the hot cue the pads play. */
export function keyboardCueCommand(
	deck: DeckId,
	slot: HotCueSlot
): { type: 'pad_keyboard_cue'; deck: DeckId; slot: HotCueSlot } {
	return { type: 'pad_keyboard_cue', deck, slot };
}

/** Send a pad's commands in order through `run`; the trigger is skipped when the shift fails. */
export async function playKeyboardPad(
	run: (command: KeyboardPadCommand) => Promise<{ ok: boolean }>,
	deck: DeckId,
	chosen: HotCueSlot,
	semitones: number
): Promise<boolean> {
	for (const command of keyboardPadCommands(deck, chosen, semitones)) {
		if (!(await run(command)).ok) return false;
	}
	return true;
}
