/**
 * The library list follows analysis as it lands (alpha.3 acceptance, Sat 5 Dec 2026).
 *
 * The own-analysis drain publishes `analysis.changed` (one envelope per
 * finished track and lane) when a BPM, key, loudness or beatgrid record lands,
 * but the library list listened only for `library.changed` kinds, so after a
 * folder import its BPM and Key columns stayed empty until a manual reload
 * while the setup screen already said the analysis was done. This turns those
 * envelopes into the list's ordinary library refresh, coalesced: a drain
 * finishing hundreds of tracks costs one refresh per window, not one per
 * track. The refresh itself keeps its own rules (it waits while a deck plays,
 * PERFMODE-04), so this only decides WHEN to ask.
 *
 * [if] analysis lands and the list never asks to refresh [then] broken, [else stop].
 * [if] a burst of envelopes asks for more than one refresh per window [then] broken, [else stop].
 */

import { subscribe, TOPIC_ANALYSIS_CHANGED } from '$lib/api/events-bus';

/** One library refresh per this window while analysis keeps landing. */
export const ANALYSIS_ROWS_REFRESH_MS = 2_000;

type Listener = (envelope: unknown) => void;
type Subscribe = (topic: string, listener: Listener) => () => void;

export interface AnalysisRefreshTimers {
	set(fn: () => void, ms: number): unknown;
	clear(handle: unknown): void;
}

const REAL_TIMERS: AnalysisRefreshTimers = {
	set: (fn, ms) => setTimeout(fn, ms),
	clear: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>)
};

/** Ask for a library refresh after analysis lands; returns the unsubscribe. */
export function subscribeLibraryAnalysisRefresh(
	requestRefresh: () => void,
	subscribeTopic: Subscribe = subscribe as unknown as Subscribe,
	timers: AnalysisRefreshTimers = REAL_TIMERS,
	windowMs: number = ANALYSIS_ROWS_REFRESH_MS
): () => void {
	let pending: unknown = null;
	const unsubscribe = subscribeTopic(TOPIC_ANALYSIS_CHANGED, () => {
		if (pending !== null) return;
		pending = timers.set(() => {
			pending = null;
			requestRefresh();
		}, windowMs);
	});
	return () => {
		unsubscribe();
		if (pending !== null) timers.clear(pending);
		pending = null;
	};
}
