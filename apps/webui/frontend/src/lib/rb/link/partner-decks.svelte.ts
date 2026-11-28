/**
 * B2BBOOTH-16134b: the live partner-deck view the deck, waveform and mixer components read.
 * Tiny on purpose: it holds no booth code, so a deck reading it never loads the B2B chunk.
 * The booth mirror is its only writer (`publishPartnerDecks`); outside a booth every entry is null.
 */
import {
	noPartnerDecks,
	samePartnerDecks,
	type PartnerDeck,
	type PartnerDecks
} from './partner-decks';

export const partnerDecks: PartnerDecks = $state(noPartnerDecks());

export function publishPartnerDecks(next: PartnerDecks): void {
	if (samePartnerDecks(partnerDecks, next)) return;
	for (const deck of [1, 2, 3, 4] as const) partnerDecks[deck] = next[deck];
}

export function partnerDeck(deck: 1 | 2 | 3 | 4): PartnerDeck | null {
	return partnerDecks[deck];
}
