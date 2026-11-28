/**
 * The Library preview bar's waveform for the focused track: the deck's own
 * overview bands (the ANLZ waveform preview a loaded deck draws), fetched
 * for the focused row only. Until they arrive the bar keeps the listing's
 * 120-column strip, so rows that are not focused cost nothing.
 *
 * Pure policy here; LibraryFocusWave.svelte wires it to the ANLZ cache.
 */
import type { AnlzEntry } from '$lib/components/rb/wave/anlz-cache.svelte';
import type { StripWaveformBands } from '$lib/components/rb/deck/strip-waveform-render';
import { resolveDeckStripPreview } from '$lib/rb/deck-strip-preview';

/** Focus must rest this long before its ANLZ is fetched: arrow-key scrolling
 * moves focus every few ms and would otherwise fetch every row it passes. */
export const FOCUS_WAVE_FETCH_DELAY_MS = 150;

/** The deck bands for a cache entry, or null while there is nothing to draw. */
export function focusWaveBands(entry: AnlzEntry | undefined): StripWaveformBands | null {
	if (entry === undefined || entry.status !== 'ready') return null;
	return resolveDeckStripPreview({
		stableId: 'focused',
		deckAnlz: entry.data,
		cachedAnlz: null,
		listingPreview: null,
		deckPending: false,
		cacheLoading: false
	}).waveform;
}

export interface FocusWaveTimers {
	setTimeout(fn: () => void, ms: number): unknown;
	clearTimeout(id: unknown): void;
}

export interface FocusWaveFetcher {
	/** The row now in focus (null when none); fetches it once focus rests. */
	focus(stableId: string | null): void;
	dispose(): void;
}

export function createFocusWaveFetcher(
	fetch: (stableId: string) => void,
	timers: FocusWaveTimers
): FocusWaveFetcher {
	let pending: unknown = null;
	const cancel = (): void => {
		if (pending !== null) timers.clearTimeout(pending);
		pending = null;
	};
	return {
		focus(stableId) {
			cancel();
			if (stableId === null) return;
			pending = timers.setTimeout(() => {
				pending = null;
				fetch(stableId);
			}, FOCUS_WAVE_FETCH_DELAY_MS);
		},
		dispose: cancel
	};
}
