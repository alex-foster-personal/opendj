/**
 * DECKCTL-9769: rekordbox Hot Cue Auto Load. With the pref off, the hot cues
 * a track has stored when it loads stay off its pads; the stored cues are not
 * touched. A pad saved after the load (a new revision) shows as normal.
 * Revisions are not filtered, so a save over a held slot still lands.
 */
import type { DeckId } from '$lib/rb/deck-slots';
import type { HotCueSlotState } from './anlz-types';

/** Per deck: the slot revisions held off the pads by the last load. */
const _heldAtLoad = new Map<DeckId, Map<string, string>>();

/** The pads a slot list shows on `deck`: every slot except one still at its held revision. */
export function visibleHotCueSlots<T extends Pick<HotCueSlotState, 'slot' | 'revision'>>(
	deck: DeckId,
	slots: readonly T[]
): T[] {
	const held = _heldAtLoad.get(deck);
	return held === undefined ? [...slots] : slots.filter((s) => held.get(s.slot) !== s.revision);
}

/** On load: hold every stored slot when `autoLoad` is off (else hold none); returns the slots the pads show. */
export function holdStoredHotCues<
	T extends Pick<HotCueSlotState, 'slot' | 'revision'> & { cue: unknown }
>(deck: DeckId, slots: readonly T[], autoLoad: boolean): T[] {
	if (autoLoad) _heldAtLoad.delete(deck);
	else
		_heldAtLoad.set(
			deck,
			new Map(slots.filter((s) => s.cue !== null).map((s) => [s.slot, s.revision]))
		);
	return visibleHotCueSlots(deck, slots);
}
