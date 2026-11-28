/**
 * Which Set notes scope the pad follows when a playlist or set opens (SETNOTE-6340h, #15743).
 * Pure: the host applies the answer. A pad pinned to Scratch stays on Scratch.
 */

/** Mirrors SCRATCH_SCOPE in store.svelte.ts (kept local so this module stays runes-free). */
const SCRATCH = 'scratch';

export type OpenedScope =
	{ kind: 'playlist'; id: string } | { kind: 'playlist_set'; id: string | number } | null;

export function nextScope(current: string, opened: OpenedScope, pinnedScratch: boolean): string {
	if (pinnedScratch) return SCRATCH;
	if (opened === null) return current;
	const id = String(opened.id).trim();
	if (id === '') throw new Error(`nextScope: empty ${opened.kind} id`);
	switch (opened.kind) {
		case 'playlist':
			return `playlist:${id}`;
		case 'playlist_set':
			return `playlist_set:${id}`;
		default: {
			const _exhaustive: never = opened;
			throw new Error(`nextScope: unhandled opened scope ${JSON.stringify(_exhaustive)}`);
		}
	}
}
