/**
 * Per-device deck offset (issue #10105): a second two-deck controller drives
 * decks 3 and 4. Mimics rekordbox's MIDI window / Serato's MIDI tab per-device
 * deck assignment (Mixxx `[Channel3]`/`[Channel4]` groups): an offset of 0 or 2
 * added to every `deck` field of an action, LED trigger and meter at dispatch.
 * Pure: type-only imports, so prefs and the device row can use it at no cost.
 *
 * Requirements (mini-PRD):
 *   ✔︎ offsetAction / offsetLedTrigger / offsetMeterOutput add the offset to every `deck` field.
 *     [if] a FLX4 play on deck 1 with offset 2 reaches the handler as deck 1 [then ⛔️] broken
 *     [if] a result outside 1..4 is returned instead of thrown [then ⛔️] broken
 *     [if] a new MidiAction or LedTrigger kind compiles without a case here [then ⛔️] broken
 *   ✔︎ resolveDeckOffset refuses offset 2 for a map that binds deck 3 or 4 natively.
 *     [if] a DDJ-FLX10 map with offset 2 is accepted [then ⛔️] broken
 *     [if] the refusal carries no reason, or the offset is not forced to 0 [then ⛔️] broken
 */

import type { DeckId } from '$lib/rb/deck-slots';
import type { DeviceMap, LedTrigger, MidiAction, MidiMeterOutput } from '$lib/rb/midi/midi-types';

/** 0 = the device drives decks 1-2 (its native map), 2 = decks 3-4. */
export type DeckOffset = 0 | 2;
export const DECK_OFFSETS = [0, 2] as const satisfies readonly DeckOffset[];

export interface DeckOffsetResolution {
	offset: DeckOffset;
	/** Why the requested offset was refused; null when it was applied. */
	refusal: string | null;
}

// ------------------------------------------------------------------ offsets

/** Shift one deck id; throws RangeError when the result leaves 1..4. */
export function offsetDeck(deck: DeckId, offset: DeckOffset): DeckId {
	const shifted = deck + offset;
	if (shifted !== 1 && shifted !== 2 && shifted !== 3 && shifted !== 4) {
		throw new RangeError(
			`offsetDeck: deck ${deck} + offset ${offset} = ${shifted} is outside 1..4`
		);
	}
	return shifted;
}

/** The action with its deck shifted; offset 0 returns the same object. */
export function offsetAction(action: MidiAction, offset: DeckOffset): MidiAction {
	if (offset === 0) return action;
	switch (action.type) {
		case 'deck_play_toggle':
		case 'deck_cue':
		case 'deck_hot_cue':
		case 'deck_beat_loop':
		case 'deck_beat_jump':
		case 'deck_auto_loop_toggle':
		case 'deck_loop_exit':
		case 'deck_sync_toggle':
		case 'deck_manual_loop_cycle':
		case 'deck_loop_in':
		case 'deck_loop_out':
		case 'deck_loop_scale':
		case 'deck_key_sync_toggle':
		case 'deck_stem_eq_toggle':
		case 'deck_key_nudge':
		case 'deck_tempo_nudge':
		case 'deck_jog':
		case 'controller_pad_mode':
		case 'controller_pad':
		case 'mixer_channel':
		case 'channel_cue':
		case 'color_fx':
		case 'deck_pitch':
		case 'browse_load':
			return { ...action, deck: offsetDeck(action.deck, offset) };
		case 'mixer_deck_pair_select':
			// The pair is unchanged: deck 1 -> 3 stays in '1-3', deck 2 -> 4 in '2-4'.
			return action.deck === undefined
				? action
				: { ...action, deck: offsetDeck(action.deck, offset) };
		case 'mixer_global':
		case 'headphone_mix':
		case 'headphone_level':
		case 'master_cue':
		case 'browse_encoder':
		case 'shift_modifier':
			return action;
		default: {
			const _exhaustive: never = action;
			throw new Error(`offsetAction: unhandled MidiAction ${JSON.stringify(_exhaustive)}`);
		}
	}
}

/** The LED trigger with its deck shifted; offset 0 returns the same object. */
export function offsetLedTrigger(trigger: LedTrigger, offset: DeckOffset): LedTrigger {
	if (offset === 0) return trigger;
	switch (trigger.kind) {
		case 'deck_playing':
		case 'deck_loaded':
		case 'loop_engaged':
		case 'loop_beats_engaged':
		case 'beat_sync_enabled':
		case 'beat_sync_effective':
		case 'stem_eq_enabled':
		case 'stem_active':
		case 'stem_solo':
		case 'pad_mode_selected':
		case 'hot_cue_present':
		case 'channel_cue_enabled':
		case 'sync_master':
			return { ...trigger, deck: offsetDeck(trigger.deck, offset) };
		case 'shift_held':
		case 'master_cue_active':
			return trigger;
		default: {
			const _exhaustive: never = trigger;
			throw new Error(`offsetLedTrigger: unhandled LedTrigger ${JSON.stringify(_exhaustive)}`);
		}
	}
}

/** The meter with its deck shifted; offset 0 returns the same object. */
export function offsetMeterOutput(meter: MidiMeterOutput, offset: DeckOffset): MidiMeterOutput {
	if (offset === 0) return meter;
	return { ...meter, deck: offsetDeck(meter.deck, offset) };
}

// --------------------------------------------------------------- resolution

/** Highest deck the map binds natively across bindings, LEDs and meters; null = no deck at all. */
export function mapMaxDeck(map: DeviceMap): DeckId | null {
	let max: DeckId | null = null;
	const consider = (deck: DeckId | undefined): void => {
		if (deck !== undefined && (max === null || deck > max)) max = deck;
	};
	for (const binding of map.bindings)
		consider('deck' in binding.action ? binding.action.deck : undefined);
	for (const rule of map.leds ?? [])
		consider('deck' in rule.trigger ? rule.trigger.deck : undefined);
	for (const meter of map.meters ?? []) consider(meter.deck);
	return max;
}

/** Accept or refuse a requested offset for a map whose highest native deck is `maxDeck`. */
export function resolveDeckOffset(
	requested: DeckOffset,
	maxDeck: DeckId | null,
	mapVendor: string
): DeckOffsetResolution {
	if (requested === 0) return { offset: 0, refusal: null };
	if (maxDeck !== null && maxDeck > 2) {
		return {
			offset: 0,
			refusal: `${mapVendor} map already binds deck ${maxDeck}; decks 3-4 offset unavailable`
		};
	}
	return { offset: requested, refusal: null };
}
