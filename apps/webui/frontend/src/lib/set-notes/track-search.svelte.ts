/**
 * SETNOTE-6340e/06: the debounced track search behind the `@` popover and the
 * right-click menu. It is the Cmd K collection search (GET /api/v1/search,
 * artist, title and partial words), reached through the store's searchTracks.
 */
import { searchTracks, type TrackHit } from './store.svelte';

const DEBOUNCE_MS = 150;

export function hitLabel(hit: TrackHit): string {
	return [hit.artist, hit.title].filter(Boolean).join(' - ') || hit.stable_id;
}

export function createTrackSearch(limit: number, searchFn: typeof searchTracks = searchTracks) {
	const state = $state({ hits: [] as TrackHit[], error: null as string | null, searched: false });
	let timer: ReturnType<typeof setTimeout> | null = null;
	let seq = 0;

	function cancel(): void {
		if (timer !== null) clearTimeout(timer);
		timer = null;
		seq++;
	}

	/** SETNOTE-15071: one retry when the first call is empty or fails (right-click menu). */
	async function _run(q: string, mine: number, attempt = 0): Promise<void> {
		const mayRetry = attempt === 0;
		try {
			const hits = await searchFn(q, limit);
			if (mine !== seq) return;
			if (hits.length > 0 || !mayRetry) {
				Object.assign(state, { hits, error: null, searched: true });
				return;
			}
			await _run(q, mine, attempt + 1);
		} catch (error) {
			if (mine !== seq) return;
			if (mayRetry) {
				await _run(q, mine, attempt + 1);
				return;
			}
			Object.assign(state, {
				hits: [],
				error: error instanceof Error ? error.message : String(error),
				searched: true
			});
		}
	}

	/** Replaces any pending search; an empty query clears the hits. */
	function query(raw: string, immediate = false): void {
		cancel();
		const q = raw.trim();
		state.searched = false;
		if (!q) {
			Object.assign(state, { hits: [], error: null });
			return;
		}
		// The old hits belong to the old query: Enter must not insert one while this one runs.
		Object.assign(state, { hits: [], error: null });
		const mine = seq;
		if (immediate) void _run(q, mine);
		else timer = setTimeout(() => void _run(q, mine), DEBOUNCE_MS);
	}

	return { state, query, cancel };
}
