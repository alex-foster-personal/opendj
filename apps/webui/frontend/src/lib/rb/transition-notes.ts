/**
 * PAIR-16831 (issue #15739, parent #10417): which adjacent playlist rows carry a
 * transition note, runeless so the unit suite loads it.
 *
 * A pairing (`GET /api/v1/pairings`) with a non-blank note matches the pair of
 * rows i-1, i when it runs from row i-1's track to row i's track. A `->`
 * pairing matches only in its own direction; a `<->` pairing matches either way.
 * When several pairings match one pair, the newest `updated_at` wins.
 */

/** The fields of a pairing the lookup reads (`PairingOut`). */
export interface TransitionNotePairing {
	pairing_id: string;
	from_stable_id: string;
	to_stable_id: string;
	direction: '->' | '<->';
	notes?: string | null;
	updated_at: string;
}

export interface TransitionNote {
	note: string;
	pairingId: string;
}

interface EdgeNote extends TransitionNote {
	updatedAt: string;
}

function edgeKey(fromStableId: string, toStableId: string): string {
	return `${fromStableId}\u0000${toStableId}`;
}

function putNewest(byEdge: Map<string, EdgeNote>, key: string, entry: EdgeNote): void {
	const existing = byEdge.get(key);
	if (existing === undefined || entry.updatedAt > existing.updatedAt) byEdge.set(key, entry);
}

/** Map keyed by the index of the second row of each adjacent pair that has a note. */
export function adjacentTransitionNotes(
	orderedStableIds: readonly string[],
	pairings: readonly TransitionNotePairing[]
): Map<number, TransitionNote> {
	const byEdge = new Map<string, EdgeNote>();
	for (const pairing of pairings) {
		const note = pairing.notes ?? '';
		if (note.trim() === '') continue;
		const entry: EdgeNote = { note, pairingId: pairing.pairing_id, updatedAt: pairing.updated_at };
		const direction = pairing.direction;
		if (direction === '->') {
			putNewest(byEdge, edgeKey(pairing.from_stable_id, pairing.to_stable_id), entry);
		} else if (direction === '<->') {
			putNewest(byEdge, edgeKey(pairing.from_stable_id, pairing.to_stable_id), entry);
			putNewest(byEdge, edgeKey(pairing.to_stable_id, pairing.from_stable_id), entry);
		} else {
			const _exhaustive: never = direction;
			throw new Error(`Unhandled pairing direction: ${String(_exhaustive)}`);
		}
	}

	const result = new Map<number, TransitionNote>();
	for (let i = 1; i < orderedStableIds.length; i++) {
		const hit = byEdge.get(edgeKey(orderedStableIds[i - 1], orderedStableIds[i]));
		if (hit !== undefined) result.set(i, { note: hit.note, pairingId: hit.pairingId });
	}
	return result;
}
