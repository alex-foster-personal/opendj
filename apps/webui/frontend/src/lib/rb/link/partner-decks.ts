/**
 * B2BBOOTH-16134b: which booth decks hold the OTHER DJ's track, from the committed booth log.
 *
 * A deck is the partner's when the last committed `load` on it was made by the other side; any
 * later op (play, cue, grab, a control) does not move it, only a load does, and `end` clears all.
 * The deck, its waveforms and its mixer strip then wear the partner colour (`--rb-partner`).
 */
import type { CommittedOp, BoothSide, DeckNo } from './booth/booth-protocol';

export interface PartnerDeck {
	/** The other DJ's name, shown as "from <name>". */
	name: string;
}

export type PartnerDecks = Record<DeckNo, PartnerDeck | null>;

export function noPartnerDecks(): PartnerDecks {
	return { 1: null, 2: null, 3: null, 4: null };
}

/** Fold `ops` (commit order) for this laptop's `side`; null side (booth off) means none. */
export function partnerDecksFromLog(
	ops: readonly Pick<CommittedOp, 'by' | 'op'>[],
	side: BoothSide | null,
	partnerName: string
): PartnerDecks {
	if (partnerName.trim() === '') throw new Error('partner decks: a partner name is required');
	let decks = noPartnerDecks();
	if (side === null) return decks;
	for (const { by, op } of ops) {
		if (op.op === 'end') decks = noPartnerDecks();
		else if (op.op === 'load') decks[op.deck] = by === side ? null : { name: partnerName };
	}
	return decks;
}

export function samePartnerDecks(a: PartnerDecks, b: PartnerDecks): boolean {
	return ([1, 2, 3, 4] as const).every(
		(deck) => (a[deck]?.name ?? null) === (b[deck]?.name ?? null)
	);
}
