/**
 * Requests panel actions (issue #15756, parent #10447, epic #10431). Plain
 * TS, no Svelte, so a unit test can drive the ordering with fakes.
 *
 * The mark waits for the load: a request is marked loaded only after
 * `loadToDeck` resolves, so a failed load leaves the request in the list
 * for the DJ to retry or dismiss.
 */

import type { CrowdRequestRow, CrowdRequestsStore } from '$lib/rb/crowd-requests-store';

export const REQUEST_DECKS = [1, 2, 3, 4] as const;
export type RequestDeck = (typeof REQUEST_DECKS)[number];
export type LoadToDeck = (stableId: string, deck: RequestDeck) => Promise<void>;

export function canLoadRequest(request: CrowdRequestRow): boolean {
	return request.stable_id !== null;
}

export async function loadThenMark(
	store: Pick<CrowdRequestsStore, 'markLoaded'>,
	loadToDeck: LoadToDeck,
	request: CrowdRequestRow,
	deck: RequestDeck
): Promise<void> {
	if (request.stable_id === null) {
		throw new Error(`crowd request ${request.id} has no track to load`);
	}
	await loadToDeck(request.stable_id, deck);
	await store.markLoaded(request.id);
}
