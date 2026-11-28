/**
 * The browser's local library index (LIBM-171).
 *
 * rekordbox, Serato, Traktor and djay all hold the library in memory once and
 * resolve every list view from it, so switching views is instant. Before this,
 * All Tracks re-walked ~23 cursor pages (11,165 rows on silver, 35 to 60 s) on
 * every switch back to it. Now the whole listing is ONE request,
 * `GET /api/v1/tracks/index`, held here until the library changes.
 *
 * Staleness is explicit: a library change calls `invalidateLibraryIndex()`,
 * after which the held copy is still served for an instant first paint (and
 * `libraryIndexIsCurrent()` says false) while the next `loadLibraryIndex()`
 * fetches a current one. Concurrent loads for one generation share a request.
 * No $state here, so node:test loads it directly.
 */

import {
	fetchCachedTrackIndex,
	fetchTrackIndex,
	revalidateTrackIndex,
	type TrackIndexItemWire,
	type TrackIndexWire
} from './api-rb';

export interface LibraryIndex {
	readonly revision: string;
	readonly items: readonly TrackIndexItemWire[];
	readonly generation: number;
}

type FetchTrackIndex = () => Promise<TrackIndexWire>;
type FetchCachedTrackIndex = () => Promise<{ wire: TrackIndexWire; etag: string } | null>;
type RevalidateTrackIndex = (etag: string) => Promise<TrackIndexWire | null>;

let fetchIndex: FetchTrackIndex = fetchTrackIndex;
let fetchCached: FetchCachedTrackIndex = fetchCachedTrackIndex;
let revalidate: RevalidateTrackIndex = revalidateTrackIndex;
let generation = 0;
let held: LibraryIndex | null = null;
type Inflight = { generation: number; promise: Promise<LibraryIndex> };

let inflight: Inflight | null = null;
/** The page's first load reads the browser's cached copy once; later loads always ask the engine. */
let cachedCopyTried = false;

/** The held index, current or not; null before the first load lands. */
export function peekLibraryIndex(): LibraryIndex | null {
	return held;
}

/** Whether the held index reflects every library change seen so far. */
export function libraryIndexIsCurrent(): boolean {
	return held !== null && held.generation === generation;
}

const invalidationListeners = new Set<() => void>();

/** A library change happened: the next load fetches, the held copy stays for paint. */
export function invalidateLibraryIndex(): void {
	generation += 1;
	for (const listener of [...invalidationListeners]) listener();
}

/** Calls `listener` after each invalidation, so a view holding rows can re-ask
 * while it stays open. Returns the unsubscribe. */
export function onLibraryIndexInvalidated(listener: () => void): () => void {
	invalidationListeners.add(listener);
	return () => {
		invalidationListeners.delete(listener);
	};
}

const replacedListeners = new Set<() => void>();

/** Calls `listener` when a launch's revalidation found the painted (cached) copy out of date and replaced
 * it, so a view showing those rows refreshes them. Returns the unsubscribe. */
export function onLibraryIndexReplaced(listener: () => void): () => void {
	replacedListeners.add(listener);
	return () => {
		replacedListeners.delete(listener);
	};
}

/** The current index: the held one, or one shared request for it. A failed
 * request rejects and leaves the held copy (and its staleness) as it was. */
export function loadLibraryIndex(): Promise<LibraryIndex> {
	if (held !== null && held.generation === generation) return Promise.resolve(held);
	if (inflight !== null && inflight.generation === generation) return inflight.promise;
	const wanted = generation;
	const first = held === null && !cachedCopyTried;
	cachedCopyTried = true;
	const fetched = first ? fetchCached() : Promise.resolve(null);
	let entry: Inflight | null = null;
	const promise = fetched
		.then((cached) =>
			cached === null ? fetchIndex().then((wire) => _hold(wire, wanted)) : _paint(cached, wanted)
		)
		.finally(() => {
			if (inflight === entry) inflight = null;
		});
	entry = { generation: wanted, promise };
	inflight = entry;
	return promise;
}

function _hold(wire: TrackIndexWire, wanted: number): LibraryIndex {
	const index: LibraryIndex = { revision: wire.revision, items: wire.items, generation: wanted };
	if (held === null || held.generation <= wanted) held = index;
	return index;
}

/** Stale-while-revalidate for a launch (PERF-MON16 round 10): the browser's cached copy is the first
 * paint, held as NOT current, and the engine revalidates it by ETag behind it. Unchanged (the usual
 * case: a 304) promotes the painted copy to current with no second parse; changed replaces it and
 * tells `onLibraryIndexReplaced` listeners. A failed revalidation leaves the copy held and not current, and
 * the next load asks the engine again. Loads made meanwhile share the revalidation. */
function _paint(cached: { wire: TrackIndexWire; etag: string }, wanted: number): LibraryIndex {
	const painted: LibraryIndex = {
		revision: cached.wire.revision,
		items: cached.wire.items,
		generation: wanted - 1
	};
	held = painted;
	const settled = revalidate(cached.etag).then((fresh): LibraryIndex => {
		if (held !== painted) return held ?? painted; // a newer load already replaced it
		held =
			fresh === null
				? { ...painted, generation: wanted }
				: { revision: fresh.revision, items: fresh.items, generation: wanted };
		if (fresh !== null) for (const listener of [...replacedListeners]) listener();
		return held;
	});
	const entry: Inflight = { generation: wanted, promise: settled };
	inflight = entry;
	const release = (): void => {
		if (inflight === entry) inflight = null;
	};
	settled.then(release, release);
	return painted;
}

/** Test seam: a fake index fetch without mocking api-rb. */
export function setFetchTrackIndexForTests(fn: FetchTrackIndex | null): void {
	fetchIndex = fn ?? fetchTrackIndex;
}

/** Test seam: the browser's cached copy and its revalidation, without mocking api-rb. */
export function setCachedTrackIndexForTests(
	cached: FetchCachedTrackIndex,
	check: RevalidateTrackIndex
): void {
	fetchCached = cached;
	revalidate = check;
}

/** Test-only reset of the held index and its generation; the cached copy reads as a miss. */
export function resetLibraryIndexForTests(): void {
	generation = 0;
	held = null;
	inflight = null;
	cachedCopyTried = false;
	replacedListeners.clear();
	fetchIndex = fetchTrackIndex;
	fetchCached = async () => null;
	revalidate = revalidateTrackIndex;
}
